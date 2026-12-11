# -*- coding: utf-8 -*-
"""P6-01：重分析收敛（下游输入未变就复用后文结果）。

硬约束：
- 收敛必须由**下游块的模型输入**证明（提示词 + 解析上下文 + 角色别名身份投影），
  不能用「摘要相似」「对白没变」这类近似判断；
- 收敛后的最终结果与保守全量传播**等价**；
- 相距很远的多个直接命中块一个都不能漏；
- 开关关闭 / 判据本身出错时退回保守传播，不改变主流程行为。
"""
from __future__ import annotations

import json
import uuid

import pytest

from analysis_pipeline import convergence
from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService, plan_reanalysis
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH
from tests.test_pipeline import _scripted_post

_GT_BY_TEXT = {g.text: g for g in GROUND_TRUTH}


def _build_env(tmp_path, name: str):
    db = str(tmp_path / f"{name}.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    novel = tmp_path / f"{name}.txt"
    novel.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(novel))
    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama"},
        chunk_target_size=200,
        chunk_min_size=100,
        chunk_max_size=400,
    )
    return store, repo, service, book_id


@pytest.fixture
def env(tmp_path, monkeypatch):
    _scripted_post(monkeypatch, dict(_GT_BY_TEXT))
    store, repo, service, book_id = _build_env(tmp_path, "p6")
    yield store, repo, service, book_id
    repo.close()
    store.close()


def _segment_id(repo, book_id, text: str) -> str:
    row = next(s for s in repo.get_dialogue_segments(book_id) if s["text"] == text)
    return f"ch{row['chapter_index']}:p{row['para_index']}:s{row['span_index']}"


def _chunk_of_segment(service, book_id, text: str) -> str:
    row = next(
        s for s in service.repo.get_dialogue_segments(book_id) if s["text"] == text
    )
    for chunk in service.pipeline.build_chunks(book_id):
        if chunk.global_start <= row["global_start"] < chunk.global_end:
            return chunk.chunk_id
    raise AssertionError(f"未找到包含 {text!r} 的 chunk")


def _state_projection(raw: str, names: dict) -> dict:
    """叙事状态的语义投影：丢掉 scene 行 id 这类与库内自增顺序相关的东西。"""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"raw": raw}
    return {
        "chapter": data.get("current_chapter"),
        "summary": data.get("recent_summary"),
        "dialogue": list(data.get("recent_dialogue") or []),
        "facts": list(data.get("important_facts") or []),
        "events": list(data.get("major_events") or []),
        "characters": sorted(
            names.get(cid, str(cid)) for cid in data.get("active_characters") or []
        ),
    }


def _projection(store, book_id):
    """业务可观测状态：对白归属（按角色名）+ 角色名 + 叙事状态语义。"""
    repo = AnalysisRepository(store.db_path)
    try:
        names = {
            c["id"]: c.get("canonical_name") or c["name"]
            for c in repo.list_characters(book_id)
        }
        segments = {
            (s["chapter_index"], s["para_index"], s["span_index"]): names.get(
                s["speaker_id"], s["speaker_id"]
            )
            for s in repo.get_dialogue_segments(book_id)
        }
        states = {
            # 两个环境各有自己的 book_id，按块序号比对（同一本书的同一位置）。
            row["chunk_id"].rsplit(":c", 1)[-1]: (
                row["summary"] or "",
                _state_projection(row["state_json"], names),
            )
            for row in repo._rows(
                "SELECT chunk_id, summary, state_json FROM narrative_states"
                " WHERE book_id = ?",
                (book_id,),
            )
        }
        return segments, sorted(names.values()), states
    finally:
        repo.close()


# ── 收敛本身 ─────────────────────────────────────────────────────


def test_converges_when_downstream_inputs_are_unchanged(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    chunks = service.pipeline.build_chunks(book_id)
    target_text = "嗯，我回来了。"
    planned, _stale, _truncated = plan_reanalysis(
        chunks,
        {_chunk_of_segment(service, book_id, target_text)},
        propagation_cap=200,
    )
    target = _segment_id(repo, book_id, target_text)
    reanalyzed = service.reanalyze_range(book_id, segment_ids=[target])

    summary = service.last_run_summary
    assert summary["converged"] is True, "输入未变的重分析应收束"
    assert summary["processed"] == len(reanalyzed)
    assert summary["reused"] == len(planned) - len(reanalyzed), "余下块按旧结果复用"
    assert 0 < len(reanalyzed) < len(planned)
    assert summary["partial"] is False, "收敛不是 partial"
    assert summary["truncated"] is False, "收敛不按传播上限截断"


def test_converged_run_equals_conservative_run(tmp_path, monkeypatch):
    """等价性：收敛跑与保守全量传播跑得到同样的业务结果。"""
    _scripted_post(monkeypatch, dict(_GT_BY_TEXT))
    conservative = _build_env(tmp_path, "conservative")
    converged = _build_env(tmp_path, "converged")
    try:
        for _store, _repo, service, book_id in (conservative, converged):
            service.analyze_book(book_id)
        target_text = "嗯，我回来了。"
        seg_c = _segment_id(conservative[1], conservative[3], target_text)
        seg_o = _segment_id(converged[1], converged[3], target_text)

        conservative[2].reanalyze_range(
            conservative[3], segment_ids=[seg_c], convergence=False
        )
        converged[2].reanalyze_range(converged[3], segment_ids=[seg_o])

        assert conservative[2].last_run_summary["converged"] is False
        assert converged[2].last_run_summary["converged"] is True
        assert (
            converged[2].last_run_summary["processed"]
            < conservative[2].last_run_summary["processed"]
        ), "收敛跑应少跑块"

        assert _projection(converged[0], converged[3]) == _projection(
            conservative[0], conservative[3]
        ), "收敛结果必须与保守全量传播等价"
    finally:
        for store, repo, _service, _book_id in (conservative, converged):
            repo.close()
            store.close()


def test_does_not_converge_when_knowledge_changes(env, monkeypatch):
    """反例：重分析改变了角色身份 → 下游输入变了，必须继续传播。"""
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    gt = dict(_GT_BY_TEXT)
    target_text = "嗯，我回来了。"
    original = gt[target_text]
    gt[target_text] = type(
        "GT",
        (),
        {"text": original.text, "speaker": "王五", "character_id": "char_999"},
    )()
    _scripted_post(monkeypatch, gt)

    reanalyzed = service.reanalyze_range(
        book_id, segment_ids=[_segment_id(repo, book_id, target_text)]
    )
    summary = service.last_run_summary
    assert summary["converged"] is False, "新角色会改变下游解析，不能收敛"
    chunk_total = len(service.pipeline.build_chunks(book_id))
    assert len(reanalyzed) > 1
    assert len(reanalyzed) <= chunk_total


def test_distant_direct_targets_are_never_skipped(env):
    """直接命中块跑到最后一个为止，收敛不能吃掉后面的目标。"""
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    first = "嗯，我回来了。"
    second = "路上可还太平？"
    first_chunk = _chunk_of_segment(service, book_id, first)
    second_chunk = _chunk_of_segment(service, book_id, second)
    assert first_chunk != second_chunk

    reanalyzed = service.reanalyze_range(
        book_id,
        segment_ids=[
            _segment_id(repo, book_id, first),
            _segment_id(repo, book_id, second),
        ],
    )
    assert first_chunk in reanalyzed
    assert second_chunk in reanalyzed, "远处直接命中块不能被收敛跳过"


# ── 开关与回退 ───────────────────────────────────────────────────


def test_setting_off_restores_conservative_propagation(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    store.set_setting("reanalysis_convergence", "off")

    chunks = service.pipeline.build_chunks(book_id)
    reanalyzed = service.reanalyze_range(
        book_id, segment_ids=[_segment_id(repo, book_id, "嗯，我回来了。")]
    )
    summary = service.last_run_summary
    assert summary["converged"] is False
    assert summary["reused"] == 0
    expected, _stale, _truncated = plan_reanalysis(
        chunks,
        {_chunk_of_segment(service, book_id, "嗯，我回来了。")},
        propagation_cap=200,
    )
    assert set(reanalyzed) == expected, "关闭开关后应恢复「命中块之后全部重跑」"


def test_signature_failure_falls_back_to_conservative(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    from analysis_pipeline.pipeline import AnalysisPipeline

    def _boom(*_args, **_kwargs):
        raise RuntimeError("签名链路不可用")

    monkeypatch.setattr(AnalysisPipeline, "prompt_signature", _boom)
    reanalyzed = service.reanalyze_range(
        book_id, segment_ids=[_segment_id(repo, book_id, "嗯，我回来了。")]
    )
    summary = service.last_run_summary
    assert summary["converged"] is False
    assert len(reanalyzed) > 1, "判据失败必须退回保守传播，而不是中断重分析"


# ── 判据本身 ─────────────────────────────────────────────────────


def test_enabled_reads_setting(env):
    store, _repo, _service, _book_id = env
    assert convergence.enabled(store) is True
    store.set_setting("reanalysis_convergence", "off")
    assert convergence.enabled(store) is False
    store.set_setting("reanalysis_convergence", "on")
    assert convergence.enabled(store) is True


def test_identity_projection_ignores_volatile_columns(env):
    """last_seen / appearance_count 每块都变，不能进身份投影（否则永不收敛）。"""
    _store, repo, service, book_id = env
    service.analyze_book(book_id)
    before = convergence.identity_projection(repo, book_id)
    character = repo.list_characters(book_id)[0]
    repo.update_character(character["id"], last_seen="999", appearance_count=42)
    assert convergence.identity_projection(repo, book_id) == before


def test_identity_projection_changes_with_new_alias(env):
    _store, repo, service, book_id = env
    service.analyze_book(book_id)
    before = convergence.identity_projection(repo, book_id)
    character = repo.list_characters(book_id)[0]
    repo.add_alias(character["id"], "老王")
    assert convergence.identity_projection(repo, book_id) != before
