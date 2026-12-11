# -*- coding: utf-8 -*-
"""P1-03：候选计算零写入、校验判定、以及「过滤前不宣称完整覆盖」。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from analysis_pipeline.candidates import ResolutionPreview
from analysis_pipeline.models import ActiveCharacter, AnalysisResult, ContextWindow, NewCharacter, SpeakerAssignment
from analysis_pipeline.resolution import CharacterResolver
from analysis_pipeline.validator import Validator
from character_engine.character_store import CharacterStore
from services.analysis_service import parse_book_text
from storage.repository import AnalysisRepository

TEXT = "第一章 小村\n\n李耀走进院子。\n“师兄，今天练什么？”\n"

_WRITE_TABLES = (
    "chapters",
    "segments",
    "scenes",
    "scene_characters",
    "analysis_results",
    "processing_history",
    "characters",
    "character_aliases",
    "narrative_states",
    "memory_items",
    "relationships",
    "character_states",
    "analysis_attempts",
    "effective_chunk_results",
)


def _counts(db_path: str) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in _WRITE_TABLES
        }
    finally:
        conn.close()


@pytest.fixture()
def harness(tmp_path, monkeypatch):
    from analysis_pipeline.pipeline import AnalysisPipeline

    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    store.add_book("b1", "测试书", str(tmp_path / "novel.txt"))
    repo.sync_book_structure("b1", parse_book_text(TEXT))

    holder: dict = {}

    def call_llm(messages, system_prompt=None, timeout_sec=None):
        holder["prompt"] = messages[0]["content"]
        return holder["response"]

    pipeline = AnalysisPipeline(repo, call_llm=call_llm)
    chunks = pipeline.build_chunks("b1")
    assert chunks, "测试语料必须能切出至少一个 chunk"
    yield db_path, repo, pipeline, chunks[0], ContextWindow(chunk=chunks[0]), holder
    repo.close()
    store.close()


def test_compute_chunk_writes_nothing(harness):
    db_path, _repo, pipeline, chunk, context, holder = harness
    holder["response"] = {
        "block_summary": "李耀回院子",
        "dialogues": [],
        "scenes": [],
        "new_characters": [],
    }
    before = _counts(db_path)

    prepared = pipeline.compute_chunk(chunk, context)

    assert _counts(db_path) == before, "候选阶段不许写任何表"
    assert prepared.chunk_id == chunk.chunk_id
    assert prepared.validation.status == "failed", "没有覆盖任何对白必须判失败"
    assert any("覆盖缺失" in issue for issue in prepared.issues)


def test_compute_keeps_broken_output_for_diagnosis(harness):
    db_path, _repo, pipeline, chunk, context, holder = harness
    holder["response"] = None  # 模型输出无法解析
    before = _counts(db_path)

    prepared = pipeline.compute_chunk(chunk, context)

    assert _counts(db_path) == before
    assert prepared.raw is None
    assert prepared.validation.status == "failed"
    assert any("JSON" in issue for issue in prepared.issues)


def test_invented_and_duplicate_segment_ids_fail_validation():
    repo_stub = _StubRepo()
    validator = Validator(repo_stub, "b1", confidence_threshold=0.8)
    result = AnalysisResult(
        chunk_id="chunk",
        block_summary="x",
        dialogues=[
            SpeakerAssignment(segment_id="ch0:p0:s1", speaker_name="李耀", confidence=0.9),
            SpeakerAssignment(segment_id="ch0:p0:s1", speaker_name="李耀", confidence=0.9),
            SpeakerAssignment(segment_id="fake:p0:s1", speaker_name="李耀", confidence=0.9),
        ],
    )
    verdict = validator.validate({"ch0:p0:s1"}, {"block_summary": "x"}, result)

    assert verdict.status == "failed"
    assert any("重复 segment_id" in issue for issue in verdict.issues)
    assert any("伪造 segment_id" in issue for issue in verdict.issues)


def test_missing_coverage_fails_and_unknown_is_allowed():
    validator = Validator(_StubRepo(), "b1", confidence_threshold=0.8)

    missing = AnalysisResult(
        chunk_id="chunk",
        block_summary="x",
        dialogues=[SpeakerAssignment(segment_id="ch0:p0:s1", speaker_name="李耀", confidence=0.9)],
    )
    verdict = validator.validate(
        {"ch0:p0:s1", "ch0:p0:s2"}, {"block_summary": "x"}, missing
    )
    assert verdict.status == "failed"
    assert any("覆盖缺失" in issue for issue in verdict.issues)

    unknown = AnalysisResult(
        chunk_id="chunk",
        block_summary="x",
        dialogues=[
            SpeakerAssignment(segment_id="ch0:p0:s1", speaker_name="未知", confidence=0.2),
            SpeakerAssignment(segment_id="ch0:p0:s2", speaker_name="未知", confidence=0.2),
        ],
    )
    relaxed = validator.validate(
        {"ch0:p0:s1", "ch0:p0:s2"}, {"block_summary": "x"}, unknown
    )
    assert relaxed.status != "failed", "无法归属不等于失败：允许未知"


def test_planned_new_character_is_not_counted_as_unresolved():
    validator = Validator(_StubRepo(), "b1", confidence_threshold=0.8)
    result = AnalysisResult(
        chunk_id="chunk",
        block_summary="x",
        dialogues=[
            SpeakerAssignment(segment_id="ch0:p0:s1", speaker_name="李耀", confidence=0.95)
        ],
    )
    without_plan = validator.validate({"ch0:p0:s1"}, {"block_summary": "x"}, result)
    with_plan = validator.validate(
        {"ch0:p0:s1"}, {"block_summary": "x"}, result, planned_new_names={"李耀"}
    )
    assert without_plan.status == "low_confidence"
    assert with_plan.status == "ok", "新建角色在发布阶段才创建，不该拖低候选定级"


def test_preview_does_not_create_characters(harness):
    db_path, repo, _pipeline, _chunk, _context, _holder = harness
    resolver = CharacterResolver(repo, "b1", create_threshold=0.8)
    before = _counts(db_path)["characters"]

    cid, canonical, needs_creation, reason = resolver.preview("李耀", confidence=0.95)

    assert cid is None
    assert needs_creation is True
    assert reason == "full-name-new"
    assert _counts(db_path)["characters"] == before, "预览阶段不许建角色"

    created, _ = resolver.resolve("李耀", confidence=0.95)
    assert created is not None
    assert _counts(db_path)["characters"] == before + 1, "只有发布阶段才分配正式 ID"


def test_assignment_validates_offered_id_and_uses_original_text(harness):
    _db_path, repo, pipeline, chunk, context, holder = harness
    li = repo.get_or_create_character("b1", "李耀")
    zhang = repo.get_or_create_character("b1", "张三")
    repo.add_alias(li, "小李")
    repo.add_alias(zhang, "小李")
    context.active_characters = [ActiveCharacter(li, "李耀"), ActiveCharacter(zhang, "张三")]
    row = repo.get_dialogue_segments("b1")[0]
    dialogue = {
        "segment_id": f"ch0:p{row['para_index']}:s{row['span_index']}",
        "speaker_id": f"char_{zhang}",
        "speaker_name": "小李",
        "confidence": 0.98,
        "text": "模型改写的句子",
    }
    holder["response"] = {"block_summary": "李耀回院子", "dialogues": [dialogue]}

    prepared = pipeline.compute_chunk(chunk, context)
    assignment = prepared.candidate.dialogues[0]
    assert (assignment.speaker_id, assignment.speaker_name) == (zhang, "张三")
    assert assignment.text == row["text"]

    dialogue["speaker_name"] = "李耀"
    prepared = pipeline.compute_chunk(chunk, context)
    assignment = prepared.candidate.dialogues[0]
    assert (assignment.speaker_id, assignment.speaker_name) == (None, "未知")
    assert prepared.previews[0].reason == "speaker_id_conflict"


def test_prompt_markers_survive_normalized_paragraph_separators(harness):
    _db_path, repo, pipeline, _chunk, _context, holder = harness
    source = "第一章 小村\n\n张三回到院子。\n\n\n嗯。\n\n   李四说道“欢迎回家。”然后笑了。"
    repo.sync_book_structure("b1", parse_book_text(source))
    chunk = pipeline.build_chunks("b1")[0]
    row = repo.get_dialogue_segments("b1")[0]
    holder["response"] = {
        "block_summary": "回家",
        "dialogues": [{
            "segment_id": f"ch0:p{row['para_index']}:s{row['span_index']}",
            "speaker_name": "李四",
            "confidence": 0.95,
        }],
    }

    prepared = pipeline.compute_chunk(chunk, ContextWindow(chunk=chunk))

    marked = holder["prompt"].split("【当前分析块】\n", 1)[1].split("\n\n【对白清单】", 1)[0]
    assert marked == chunk.text.replace("欢迎回家。", "【对话1】欢迎回家。【/对话】")
    assert prepared.candidate.dialogues[0].text == "欢迎回家。"


class _StubRepo:
    """Validator 只读少量接口；候选校验不该依赖真实数据库。"""

    def get_character_by_name(self, book_id, name):
        return None

    def get_character(self, character_id):
        return None
