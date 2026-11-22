# -*- coding: utf-8 -*-
"""P1-07：只有一个发布入口，且重分析失败不毁掉旧结果。"""
from __future__ import annotations

import os
import re
import sqlite3

import pytest

from analysis_pipeline.models import ContextWindow
from character_engine.character_store import CharacterStore
from services.analysis_service import parse_book_text
from storage.publishing import PublishBaseline
from storage.repository import AnalysisRepository

TEXT = "第一章 小村\n\n李耀走进院子。\n“师兄，今天练什么？”\n"

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 只有这些模块可以写段级归属；其它任何地方出现 = 第二套发布入口。
ALLOWED_DIRECT_WRITERS = {
    os.path.join("src", "storage", "repository.py"),
}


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

    holder: dict = {"response": None, "error": None}

    def call_llm(messages, system_prompt=None, timeout_sec=None):
        if holder["error"] is not None:
            raise holder["error"]
        return holder["response"]

    pipeline = AnalysisPipeline(repo, call_llm=call_llm)
    chunks = pipeline.build_chunks("b1")
    yield db_path, repo, store, pipeline, chunks[0], ContextWindow(chunk=chunks[0]), holder
    store.close()
    repo.close()


def _ok_response(repo) -> dict:
    return {
        "block_summary": "李耀回院子",
        "dialogues": [
            {
                "segment_id": seg_id,
                "speaker_id": "",
                "speaker_name": "李耀",
                "confidence": 0.95,
                "tone": "平静",
            }
            for seg_id in _dialogue_ids(repo, "b1")
        ],
        "scenes": [],
        "new_characters": [],
    }


def test_failed_reanalysis_keeps_previous_results(env):
    _db, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _ok_response(repo)

    priced = pipeline.run_chunk(chunk, context)
    assert priced is not None
    stored = repo.get_analysis_result("b1", chunk.chunk_id)
    assert stored is not None and stored["status"] == "ok"
    segment_id = _dialogue_ids(repo, "b1")[0]
    speaker_before = repo.resolve_segment("b1", segment_id)["speaker_id"]
    assert speaker_before is not None

    # 第二次：模型直接失败
    holder["error"] = RuntimeError("provider down")
    with pytest.raises(RuntimeError):
        pipeline.run_chunk(chunk, context)

    still = repo.get_analysis_result("b1", chunk.chunk_id)
    assert still is not None and still["id"] == stored["id"], "失败不得抹掉旧结果"
    assert repo.resolve_segment("b1", segment_id)["speaker_id"] == speaker_before


def test_cancelled_reanalysis_keeps_previous_results(env):
    _db, repo, _store, pipeline, chunk, context, holder = env
    holder["response"] = _ok_response(repo)
    pipeline.run_chunk(chunk, context)
    stored = repo.get_analysis_result("b1", chunk.chunk_id)

    identity = repo.ensure_book_identity("b1")
    repo.create_job("job-9", "b1", identity["revision_id"], identity["chunk_plan_id"])
    repo.update_job_state("job-9", "running")
    repo.request_job_cancel("job-9")

    from storage.publishing import PublishStale

    with pytest.raises(PublishStale):
        pipeline.run_chunk(
            chunk,
            context,
            job_context={
                "job_id": "job-9",
                "cancel_seq": 0,
                "manual_revision": repo.get_manual_revision("b1"),
            },
        )

    assert repo.get_analysis_result("b1", chunk.chunk_id)["id"] == stored["id"]


def test_no_second_publish_entry_writes_attribution():
    """除仓储层外，任何模块都不允许直接 UPDATE segments 的归属列。"""
    pattern = re.compile(
        r"UPDATE\s+segments\s+SET[^\"']*speaker_(id|source)", re.I
    )
    offenders: list[str] = []
    for root, _dirs, files in os.walk(os.path.join(REPO_ROOT, "src")):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            relative = os.path.relpath(path, REPO_ROOT)
            if relative in ALLOWED_DIRECT_WRITERS:
                continue
            with open(path, encoding="utf-8") as handle:
                if pattern.search(handle.read()):
                    offenders.append(relative)
    assert offenders == [], f"发现第二套段级归属写入：{offenders}"


def test_pre_clear_path_is_gone():
    """局部重分析不得再「先清结果再计算」。"""
    service = os.path.join(REPO_ROOT, "src", "services", "analysis_service.py")
    with open(service, encoding="utf-8") as handle:
        source = handle.read()
    assert "_clear_chunk_results" not in source
    assert "clear_analysis_result" not in source
