# -*- coding: utf-8 -*-
"""M9 验收：局部重新分析（单段修正覆盖旧结果、范围外不受影响、
版本关联、状态重建）。"""
import uuid

import pytest

from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH
from tests.test_pipeline import _scripted_post


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "r9.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    f = tmp_path / "novel.txt"
    f.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(f))
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text)
    service = AnalysisService.build(
        store, repo, {"llm_mode": "ollama"},
        chunk_target_size=200, chunk_min_size=100, chunk_max_size=400,
    )
    yield store, repo, service, book_id
    repo.close()
    store.close()


def _name_by_id(repo, book_id):
    return {c["id"]: c["name"] for c in repo.list_characters(book_id)}


def _seg_text(repo, book_id, text):
    return next(
        s for s in repo.get_dialogue_segments(book_id) if s["text"] == text
    )


def _chunk_id_of_segment(service, repo, book_id, seg) -> str:
    """定位包含该段的 chunk id（与 reanalyze_range 的判定同构）。"""
    for chunk in service.pipeline.build_chunks(book_id):
        if chunk.global_start <= seg["global_start"] < chunk.global_end:
            return chunk.chunk_id
    raise AssertionError(f"未找到包含 {seg['text']!r} 的 chunk")


def test_reanalyze_single_segment_overrides(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    name_by_id = _name_by_id(repo, book_id)

    target = _seg_text(repo, book_id, "嗯，我回来了。")
    assert name_by_id[target["speaker_id"]] == "李四"
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"

    # 打桩改为错误应答：该句 → 张三
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    wrong = type("GT", (), {
        "text": "嗯，我回来了。",
        "speaker": "张三",
        "character_id": "char_003",
    })()
    gt_by_text["嗯，我回来了。"] = wrong
    _scripted_post(monkeypatch, gt_by_text)

    progress = []
    # 本条验证的是「传播」语义（P6-01 收敛默认开，会按证书提前收束），
    # 因此显式关掉收敛，让它跑完整的保守范围。
    reanalyzed = service.reanalyze_range(
        book_id, segment_ids=[seg_id], convergence=False,
        progress_cb=lambda current, total, _message: progress.append((current, total)),
    )
    expected_chunk = _chunk_id_of_segment(service, repo, book_id, target)
    # §25 范围传播：命中块及其之后的所有块都重跑（后文上下文依赖前文归属）。
    assert expected_chunk in reanalyzed, "目标段所在 chunk 必须被重分析"
    assert len(reanalyzed) > 1, "重分析应按时序向后传播，而非只跑命中块"
    assert reanalyzed[0] == expected_chunk, "应从最早的命中块开始"
    assert len(reanalyzed) == len(set(reanalyzed)), "不应重复重分析同一 chunk"
    assert progress == [(0, 0)] + [
        (completed, len(reanalyzed)) for completed in range(len(reanalyzed) + 1)
    ]

    updated = _seg_text(repo, book_id, "嗯，我回来了。")
    assert name_by_id[updated["speaker_id"]] == "张三", "单段重分析应覆盖旧结果"
    # 范围外不受影响
    other = _seg_text(repo, book_id, "最近好吗？")
    assert name_by_id[other["speaker_id"]] == "张三"
    other2 = _seg_text(repo, book_id, "路上可还太平？")
    assert name_by_id[other2["speaker_id"]] == "张三"


def test_reanalyze_chapter_scope(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    name_by_id = _name_by_id(repo, book_id)

    ch1_seg = _seg_text(repo, book_id, "是他回来了。")  # 第一章
    ch2_seg = _seg_text(repo, book_id, "路上可还太平？")  # 第二章
    ch2_name_before = name_by_id[ch2_seg["speaker_id"]]

    # 打桩：第一章全部改为 李四
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    for g in GROUND_TRUTH:
        if g.chapter == "第一章 归乡":
            gt_by_text[g.text] = type("GT", (), {
                "text": g.text, "speaker": "李四", "character_id": "char_004",
            })()
    _scripted_post(monkeypatch, gt_by_text)

    reanalyzed = service.reanalyze_range(book_id, chapter_index=0, convergence=False)
    assert reanalyzed, "第一章应被重分析"

    updated = _seg_text(repo, book_id, "是他回来了。")
    assert name_by_id[updated["speaker_id"]] == "李四"
    # §25 范围传播：命中块之后的 chunk（含第二章）也在重跑范围内。
    ch2_chunk = _chunk_id_of_segment(service, repo, book_id, ch2_seg)
    assert ch2_chunk in reanalyzed, "重分析应按时序传播到后续章节的 chunk"
    # 关键不变量：范围外的对白归属保持一致（本轮打桩对第一章之外返回 ground
    # truth，因此重跑不应改变第二章任何归属）。
    ch2_after = _seg_text(repo, book_id, "路上可还太平？")
    assert name_by_id[ch2_after["speaker_id"]] == ch2_name_before


def test_reanalyze_records_version(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    target = _seg_text(repo, book_id, "你真的要走吗？")
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"

    version_id = repo.create_analysis_version(
        book_id, "v-reanalyze", model_name="test-model", prompt_version="speaker-v1.0"
    )
    reanalyzed = service.reanalyze_range(
        book_id, segment_ids=[seg_id], version_id=version_id
    )
    assert reanalyzed
    chunk_id = reanalyzed[0]
    result = repo.get_analysis_result(book_id, chunk_id)
    assert result is not None
    assert result["analysis_version_id"] == version_id


def test_reanalyze_uses_prior_state(env, monkeypatch):
    """重分析后续 chunk 时，提示词应带上前序叙事状态。"""
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    prompts: list[str] = []
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text, capture=prompts)

    target = _seg_text(repo, book_id, "弟子知错，不该私下山门。")
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"
    service.reanalyze_range(book_id, segment_ids=[seg_id])

    assert any("【叙事状态】" in p for p in prompts), "重分析应重建前序叙事状态"
    assert any("测试块" in p for p in prompts)


def test_reanalyze_unknown_segment_noop(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    assert service.reanalyze_range(book_id, segment_ids=["ch999:p0:s0"]) == []
    assert service.reanalyze_range(book_id, segment_ids=["坏格式"]) == []


def test_reanalyze_llm_failure_does_not_blank_attribution(env, monkeypatch):
    """回归：重分析遇到 LLM 不可用时，上一次成功的归属必须原样保留。

    旧实现由 ``_clear_chunk_results`` 在重分析**开始前**就清空 chunk 区间的段归属，
    而 LLM 失败被上层吞掉（``_call_ollama`` 返回 None → 空结果），于是旧归属被
    永久抹掉且无任何记录可恢复——真实库曾因此留下 554 条空白。
    归属现在完全由 resolve 阶段在拿到结果后写入，失败路径不再触碰它。
    """
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    before = {
        s["id"]: s["speaker_id"]
        for s in repo.get_dialogue_segments(book_id)
        if s["speaker_id"] is not None
    }
    assert before, "前置条件：全量分析后应有已归属对白"

    def _unreachable(url, json=None, headers=None, timeout=None):
        raise RuntimeError("模拟 LLM 不可达")

    monkeypatch.setattr("character_engine.llm_analyzer.httpx.post", _unreachable)
    monkeypatch.setattr(
        "character_engine.llm_analyzer.LLMAnalyzer.probe_ollama",
        lambda self: True,
    )

    target = next(
        s for s in repo.get_dialogue_segments(book_id)
        if s["speaker_id"] is not None
    )
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"

    service.reanalyze_range(book_id, segment_ids=[seg_id])

    after = {
        s["id"]: s["speaker_id"]
        for s in repo.get_dialogue_segments(book_id)
        if s["speaker_id"] is not None
    }
    assert after == before, "LLM 失败的重分析不得清空既有归属"
    assert service.last_run_summary["failed"] > 0
    assert service.last_run_summary["processed"] == 0


def test_reanalyze_appends_result_and_refreshes_projection(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    target = _seg_text(repo, book_id, "那就算了。")
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"
    reanalyzed = service.reanalyze_range(book_id, segment_ids=[seg_id])
    chunk_id = reanalyzed[0]

    # P1-07：结果按版本追加（历史保留），读取只认最新一条
    results = repo._rows(
        "SELECT * FROM analysis_results WHERE book_id = ? AND chunk_id = ? "
        "ORDER BY id",
        (book_id, chunk_id),
    )
    assert len(results) >= 2, "重分析必须保留旧结果，而不是先清后写"
    latest = repo.get_analysis_result(book_id, chunk_id)
    assert latest["id"] == results[-1]["id"]

    # 处理历史是「本轮运行日志」，重分析后仍是完整三个阶段
    stages = repo.get_processing_history(book_id, chunk_id)
    assert {s["stage"] for s in stages} >= {"analyze", "resolve", "validate"}
    assert all(s["status"] == "done" for s in stages)
