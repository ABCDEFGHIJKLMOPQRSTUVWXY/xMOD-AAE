# -*- coding: utf-8 -*-
"""P1-06：单块原子发布、基线复核与安全投影。"""
from __future__ import annotations

import sqlite3

import pytest

from analysis_pipeline.models import ContextWindow
from character_engine.character_store import CharacterStore
from services.analysis_service import parse_book_text
from services.manual_overrides import ManualOverrideService
from storage.publishing import PublishBaseline
from storage.repository import AnalysisRepository

TEXT = "第一章 小村\n\n李耀走进院子。\n“师兄，今天练什么？”\n"

_TRACKED = (
    "segments",
    "scenes",
    "analysis_results",
    "narrative_states",
    "analysis_attempts",
    "effective_chunk_results",
    "characters",
)


def _counts(db_path: str) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in _TRACKED
        }
    finally:
        conn.close()


def _dialogue_ids(repo, book_id: str) -> list[str]:
    ids: list[str] = []
    for chapter in repo.get_chapters(book_id):
        for seg in repo.get_segments_by_chapter(chapter["id"]):
            if seg["type"] == "dialogue":
                ids.append(
                    f"ch{chapter['chapter_index']}:p{seg['para_index']}:s{seg['span_index']}"
                )
    return ids


@pytest.fixture()
def env(tmp_path):
    from analysis_pipeline.pipeline import AnalysisPipeline

    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    store.add_book("b1", "测试书", str(tmp_path / "novel.txt"))
    repo.sync_book_structure("b1", parse_book_text(TEXT))

    holder: dict = {"response": None}

    def call_llm(messages, system_prompt=None, timeout_sec=None):
        return holder["response"]

    pipeline = AnalysisPipeline(repo, call_llm=call_llm)
    chunks = pipeline.build_chunks("b1")
    yield db_path, repo, store, pipeline, chunks[0], ContextWindow(chunk=chunks[0]), holder
    store.close()
    repo.close()


def _response(confidence: float = 0.95, speaker: str = "李耀") -> dict:
    return {
        "block_summary": "李耀回院子",
        "dialogues": [],  # 由调用方补齐 segment_id
        "scenes": [],
        "new_characters": [],
        "_confidence": confidence,
        "_speaker": speaker,
    }


def _fill_dialogues(repo, response: dict) -> dict:
    confidence = response.pop("_confidence")
    speaker = response.pop("_speaker")
    response["dialogues"] = [
        {
            "segment_id": seg_id,
            "speaker_id": "",
            "speaker_name": speaker,
            "confidence": confidence,
            "tone": "平静",
        }
        for seg_id in _dialogue_ids(repo, "b1")
    ]
    return response


def test_publish_rolls_back_on_write_failure(env, monkeypatch):
    db_path, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _fill_dialogues(repo, _response())
    prepared = pipeline.compute_chunk(chunk, context)
    assert prepared.publishable, prepared.validation.issues
    before = _counts(db_path)

    def boom(*args, **kwargs):
        raise RuntimeError("injected write failure")

    monkeypatch.setattr(repo, "save_analysis_result", boom)
    with pytest.raises(RuntimeError):
        pipeline.publish_chunk(
            prepared,
            baseline=PublishBaseline(manual_revision=repo.get_manual_revision("b1")),
        )

    after = _counts(db_path)
    assert after == before, "写入失败必须整体回滚，不能留下部分投影"
    assert repo.get_book_identity("b1")["current_revision_id"]


def test_cancel_confirmed_blocks_publish(env):
    db_path, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _fill_dialogues(repo, _response())
    prepared = pipeline.compute_chunk(chunk, context)
    before = _counts(db_path)
    assert prepared.publishable

    identity = repo.ensure_book_identity("b1")
    repo.create_job("job-1", "b1", identity["revision_id"], identity["chunk_plan_id"])
    repo.update_job_state("job-1", "running")
    repo.request_job_cancel("job-1")

    from storage.publishing import PublishStale

    with pytest.raises(PublishStale) as excinfo:
        pipeline.run_chunk(
            chunk,
            context,
            job_context={
                "job_id": "job-1",
                "cancel_seq": 0,
                "manual_revision": repo.get_manual_revision("b1"),
            },
        )

    assert excinfo.value.reason.startswith("stale")
    assert _counts(db_path) == before, "取消已确认后不得发布任何投影"


def test_manual_revision_change_blocks_publish(env):
    db_path, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _fill_dialogues(repo, _response())
    prepared = pipeline.compute_chunk(chunk, context)
    stale_revision = repo.get_manual_revision("b1")
    repo.bump_manual_revision("b1")
    before = _counts(db_path)

    outcome = pipeline.publish_chunk(
        prepared, baseline=PublishBaseline(manual_revision=stale_revision)
    )

    assert outcome.stale is True
    assert outcome.reason == "stale:manual_revision_changed"
    assert _counts(db_path) == before, "人工改过之后，迟到的模型结果不能写库"


def test_manual_attribution_wins_over_late_result(env):
    _db, repo, _store, pipeline, chunk, context, holder = env
    service = ManualOverrideService(repo)
    segment_id = _dialogue_ids(repo, "b1")[0]
    manual_character = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    service.set_speaker("b1", segment_id, manual_character)

    holder["response"] = _fill_dialogues(repo, _response())
    prepared = pipeline.compute_chunk(chunk, context)
    pipeline.publish_chunk(
        prepared, baseline=PublishBaseline(manual_revision=repo.get_manual_revision("b1"))
    )

    row = repo.resolve_segment("b1", segment_id)
    assert row["speaker_id"] == manual_character, "人工归属不能被迟到的模型结果覆盖"
    assert row["speaker_source"] == "manual"


def test_validation_failed_keeps_attempt_without_projection(env):
    db_path, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = {"block_summary": "空", "dialogues": [], "scenes": []}
    prepared = pipeline.compute_chunk(chunk, context)
    before = _counts(db_path)

    outcome = pipeline.publish_chunk(
        prepared, baseline=PublishBaseline(manual_revision=repo.get_manual_revision("b1"))
    )

    assert outcome.reason == "validation_failed"
    assert len(repo.list_attempts("b1")) == 1, "候选必须留档才能诊断"
    after = _counts(db_path)
    for table in ("segments", "scenes", "analysis_results", "effective_chunk_results"):
        assert after[table] == before[table], f"{table} 不该被失败的候选改动"


def test_low_confidence_does_not_create_identity(env):
    db_path, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _fill_dialogues(repo, _response(confidence=0.5))
    prepared = pipeline.compute_chunk(chunk, context)
    assert prepared.validation.status == "low_confidence"

    outcome = pipeline.publish_chunk(
        prepared, baseline=PublishBaseline(manual_revision=repo.get_manual_revision("b1"))
    )

    assert outcome.published is True
    assert outcome.safe_projection is True
    names = {row["name"] for row in repo.list_characters("b1")}
    assert "李耀" not in names, "low_confidence 不能把不确定的新身份提升为确定角色"
    segment_id = _dialogue_ids(repo, "b1")[0]
    assert repo.resolve_segment("b1", segment_id)["speaker_id"] is None
    assert repo.get_analysis_result("b1", chunk.chunk_id)["status"] == "low_confidence"
