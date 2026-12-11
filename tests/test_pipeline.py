# -*- coding: utf-8 -*-
"""M4 验收（pipeline/service 层）：端到端说话人归属、进度、中断、续跑、
processing_history、resolution 最小版（含别名/新角色/代词 unresolved）。"""
import json as _json
import re
import threading
import uuid

import pytest

from analysis_pipeline.models import NewCharacter
from analysis_pipeline.resolution import CharacterResolver
from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import (
    CHARACTERS,
    FULL_TEXT,
    GROUND_TRUTH,
)
from tests.metrics import compute_metrics

_MARK_RE = re.compile(r"【对话(\d+)】(.*?)【/对话】", re.S)
_SEGMENT_LINE_RE = re.compile(r"【对话(\d+)】→ segment_id: (\S+)")


def _between(text: str, start: str, end: str | None) -> str:
    s = text.index(start) + len(start)
    if end:
        e = text.find(end, s)
        if e == -1:
            e = len(text)
    else:
        e = len(text)
    return text[s:e]


def _scripted_post(monkeypatch, gt_by_text, unresolved_texts=(), capture=None):
    """按 ground truth 返回完美应答；未命中/未解析的对白 → 未知。

    每次请求解析【对白清单】与【对话N】标记，逐条生成对话归属。
    """

    def fake_post(url, json=None, headers=None, timeout=None):
        messages = json["messages"]
        user = next(
            m["content"]
            for m in messages
            if m["role"] == "user" and "【当前分析块】" in m["content"]
        )
        if capture is not None:
            capture.append(user)
        marked = _between(user, "【当前分析块】", "【后文】")
        mapping: dict[int, str] = {}
        for line in _between(user, "【对白清单】", None).splitlines():
            m = _SEGMENT_LINE_RE.match(line.strip())
            if m:
                mapping[int(m.group(1))] = m.group(2)

        dialogues = []
        for n, seg_id in mapping.items():
            match = next(
                (m for m in _MARK_RE.finditer(marked) if int(m.group(1)) == n),
                None,
            )
            text = match.group(2) if match else ""
            gt = gt_by_text.get(text)
            if gt is not None and text not in unresolved_texts:
                dialogues.append(
                    {
                        "segment_id": seg_id,
                        "speaker_id": f"char_{gt.character_id}",
                        "speaker_name": gt.speaker,
                        "confidence": 0.95,
                        "tone": "平静",
                    }
                )
            else:
                dialogues.append(
                    {
                        "segment_id": seg_id,
                        "speaker_id": "",
                        "speaker_name": "未知",
                        "confidence": 0.1,
                        "tone": "",
                    }
                )
        payload = {
            "block_summary": "测试块",
            "scenes": [{"summary": "s", "location": "村口", "time_context": "t"}],
            "dialogues": dialogues,
            "new_characters": [],
            "character_updates": [],
            "relationship_updates": [],
            "events": [],
            "facts": [],
        }
        data = {"message": {"content": _json.dumps(payload, ensure_ascii=False)}}

        class Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return data

        return Resp()

    monkeypatch.setattr("character_engine.llm_analyzer.httpx.post", fake_post)
    monkeypatch.setattr(
        "character_engine.llm_analyzer.LLMAnalyzer.probe_ollama",
        lambda self: True,
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "eval.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)

    book_id = str(uuid.uuid4())
    book_file = tmp_path / "novel.txt"
    book_file.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(book_file))

    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text)

    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama"},
        chunk_target_size=200,
        chunk_min_size=100,
        chunk_max_size=400,
    )
    yield store, repo, service, book_id
    repo.close()
    store.close()


def _name_by_id(repo, book_id):
    return {c["id"]: c["name"] for c in repo.list_characters(book_id)}


def _segments_by_text(repo, book_id):
    return {s["text"]: s for s in repo.get_dialogue_segments(book_id)}


def test_end_to_end_attribution_matches_gt(env):
    store, repo, service, book_id = env
    profiles, _ = service.analyze_book(book_id)
    assert len(profiles) >= 5

    name_by_id = _name_by_id(repo, book_id)
    segs = _segments_by_text(repo, book_id)
    for gt in GROUND_TRUTH:
        seg = segs.get(gt.text)
        assert seg is not None, f"ground truth 对白未落库: {gt.text!r}"
        speaker = name_by_id.get(seg["speaker_id"])
        assert speaker == gt.speaker, (
            f"{gt.text!r}: 期望 {gt.speaker}，实际 {speaker}"
        )


def test_speaker_accuracy_perfect(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)

    name_by_id = _name_by_id(repo, book_id)
    predictions = []
    for seg in repo.get_dialogue_segments(book_id):
        gt = next((g for g in GROUND_TRUTH if g.text == seg["text"]), None)
        if gt is None:
            continue
        predictions.append(
            {
                "chapter": gt.chapter,
                "para_index": gt.para_index,
                "span_index": gt.span_index,
                "text": seg["text"],
                "speaker": name_by_id.get(seg["speaker_id"]),
                "character_id": name_by_id.get(seg["speaker_id"]),
                "scene": None,
                "confidence": 0.0,
                "validation_passed": True,
            }
        )
    gt_renamed = [
        type("GT", (), {
            "chapter": g.chapter,
            "para_index": g.para_index,
            "span_index": g.span_index,
            "text": g.text,
            "speaker": g.speaker,
            "character_id": CHARACTERS[g.character_id],
            "scene": g.scene,
        })()
        for g in GROUND_TRUTH
    ]
    metrics = compute_metrics(predictions, gt_renamed)
    assert metrics["speaker_accuracy"] == 1.0
    assert metrics["character_resolution_accuracy"] == 1.0
    assert metrics["dialogue_coverage"] == 1.0
    assert metrics["unknown_speaker_rate"] == 0.0


def test_case4_cross_chunk_dialogue_resolved(env):
    """case4 第二句「那就算了。」依赖上一 chunk 上下文 → 丁铃铛。"""
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    seg = _segments_by_text(repo, book_id)["那就算了。"]
    name = _name_by_id(repo, book_id)[seg["speaker_id"]]
    assert name == "丁铃铛"


def test_recent_speakers_returns_prior_chunk_speakers(env):
    """S2 回归：_recent_speakers 应返回前序 chunk 已落库的说话人名（不再恒空）。"""
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    chunks = service.pipeline.build_chunks(book_id)
    assert len(chunks) >= 2

    # 前部 chunk 覆盖前几章（含 GT 对白），前序结果必有真实说话人
    checked = 0
    for chunk in chunks[1:5]:
        speakers = service.pipeline._recent_speakers(book_id, chunk)
        if not speakers:
            continue
        checked += 1
        # 说话人应为角色名单中的正式人名，且不含「未知」
        known = {c["name"] for c in repo.list_characters(book_id)}
        assert any(s in known for s in speakers), (
            f"chunk {chunk.chunk_id} 说话人 {speakers} 不在角色名单 {known}"
        )
        assert all(s != "未知" for s in speakers), (
            f"chunk {chunk.chunk_id} 不应把「未知」当说话人"
        )
    assert checked >= 1, "前序 chunk 至少应有一个返回真实说话人"


def test_recent_speakers_excludes_current_and_future_chunks(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    chunks = service.pipeline.build_chunks(book_id)
    chunk = chunks[1]

    speakers_before = service.pipeline._recent_speakers(book_id, chunk)
    future = next(s for s in repo.get_dialogue_segments(book_id) if s["global_start"] >= chunk.global_end)
    cid = repo.get_or_create_character(book_id, "后文角色")
    repo.update_segment_attribution(future["id"], cid, source="manual")

    assert service.pipeline._recent_speakers(book_id, chunk) == speakers_before


def test_processing_history_and_results(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    chunks = repo.get_processed_chunks(book_id)
    assert chunks, "应有已分析 chunk"
    for chunk_id in chunks:
        stages = repo.get_processing_history(book_id, chunk_id)
        assert {s["stage"] for s in stages} >= {"analyze", "resolve"}
        assert all(s["status"] == "done" for s in stages)
        result = repo.get_analysis_result(book_id, chunk_id)
        assert result is not None and result["status"] == "ok"


def test_progress_callback_sequence(env):
    store, repo, service, book_id = env
    progress: list[tuple[int, int]] = []

    def cb(cur, total, msg):
        assert cur == len(repo.get_done_chunks(book_id))
        progress.append((cur, total))

    service.analyze_book(book_id, progress_cb=cb)
    total = progress[-1][1]
    assert total > 0
    assert progress == [(0, 0)] + [(completed, total) for completed in range(total + 1)]

    reused = []
    service.analyze_book(book_id, progress_cb=lambda c, t, _msg: reused.append((c, t)))
    assert service.last_run_summary["reused"] == total
    assert reused == progress


def test_interrupt_and_resume(env):
    store, repo, service, book_id = env
    cancel = threading.Event()
    total = [None]
    first_run = {"n": 0}

    def cb(cur, total_chunks, msg):
        total[0] = total_chunks
        if first_run["n"] >= 1:
            cancel.set()
        first_run["n"] += 1

    service.analyze_book(book_id, progress_cb=cb, cancel_event=cancel)
    done_after_cancel = len(repo.get_done_chunks(book_id))
    assert total[0] is not None
    assert done_after_cancel < total[0], "中断后不应处理完全部 chunk"

    # 续跑：跳过已完成 chunk（含 low_confidence），补完剩余
    service.analyze_book(book_id)
    done_after_resume = len(repo.get_done_chunks(book_id))
    assert done_after_resume == total[0]
    # 再跑一次：无新 chunk 可跑
    service.analyze_book(book_id)
    assert len(repo.get_done_chunks(book_id)) == done_after_resume


def test_segments_persisted_with_speaker_ids(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    rows = repo.get_dialogue_segments(book_id)
    with_speaker = [r for r in rows if r["speaker_id"] is not None]
    assert with_speaker, "应有已归属说话人的对白分段"
    assert any(r["scene_id"] is not None for r in rows), "场景归属应写入"


def test_narrative_state_flows_into_next_chunk_prompt(env, monkeypatch):
    """M7：前一 chunk 的叙事状态注入后续 chunk 的提示词。"""
    store, repo, service, book_id = env
    prompts: list[str] = []
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text, capture=prompts)
    service.analyze_book(book_id)

    state_sections = [p for p in prompts if "【叙事状态】" in p]
    assert state_sections, "后续 chunk 的提示词应包含叙事状态"
    # scripted 应答的 block_summary=测试块 应出现在后续 chunk 的状态注入中
    assert any("测试块" in p for p in state_sections)
    # 活跃角色（【活跃角色】）从叙事状态注入
    active_sections = [p for p in prompts if "【活跃角色】" in p]
    assert active_sections

    # 状态持久化：最后一条 narrative_states 可恢复
    latest = repo.get_latest_narrative_state(book_id)
    assert latest is not None
    assert "测试块" in latest["state_json"]


def test_pronoun_unresolved_does_not_create_character(env, monkeypatch):
    """LLM 输出代词「他」→ resolver 返回 unresolved，不创建角色。"""
    store, repo, service, book_id = env
    # 重打桩：把「嗯，我回来了。」的说话人输出为代词「他」
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text, unresolved_texts=("嗯，我回来了。",))
    service.analyze_book(book_id)

    seg = _segments_by_text(repo, book_id)["嗯，我回来了。"]
    assert seg["speaker_id"] is None
    names = {c["name"] for c in repo.list_characters(book_id)}
    assert "他" not in names


# ── resolution 最小版单元测试 ──────────────────────────────────────
@pytest.fixture
def resolver_env(tmp_path):
    db = str(tmp_path / "r.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b1", "书", "/tmp/b.txt")
    yield repo, CharacterResolver(repo, "b1")
    repo.close()
    store.close()


def test_resolve_exact_name(resolver_env):
    repo, resolver = resolver_env
    cid = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    resolved, canonical = resolver.resolve("李耀")
    assert resolved == cid and canonical == "李耀"


def test_resolve_alias(resolver_env):
    repo, resolver = resolver_env
    cid = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    repo.add_alias(cid, "李师兄", alias_type="称呼", confidence=0.9)
    resolved, canonical = resolver.resolve("李师兄")
    assert resolved == cid and canonical == "李耀"


def test_resolve_creates_new_character(resolver_env):
    repo, resolver = resolver_env
    cid, canonical = resolver.resolve("铁柱")
    assert cid is not None and canonical == "铁柱"
    assert repo.get_character(cid)["name"] == "铁柱"


def test_resolve_declared_new_character_with_aliases(resolver_env):
    repo, resolver = resolver_env
    cid, _ = resolver.resolve(
        "玄真长老",
        new_characters=[NewCharacter(name="玄真长老", aliases=["白袍老者"])],
    )
    assert cid is not None
    assert repo.get_alias("b1", "白袍老者")["character_id"] == cid


def test_resolve_pronouns_unresolved(resolver_env):
    repo, resolver = resolver_env
    for pronoun in ("他", "她", "它", "未知", "", "unknown"):
        cid, _ = resolver.resolve(pronoun)
        assert cid is None, f"{pronoun!r} 不应创建角色"
    assert repo.list_characters("b1") == []
