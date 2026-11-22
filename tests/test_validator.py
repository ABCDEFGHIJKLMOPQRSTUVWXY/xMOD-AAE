# -*- coding: utf-8 -*-
"""M6 验收：Validation 五级校验（非法 JSON、缺字段、伪造/重复/遗漏
segment_id、speaker_id 不存在、低置信度、状态冲突、ID 不稳定）。"""
import pytest

from analysis_pipeline.models import (
    AnalysisResult,
    NewCharacter,
    SpeakerAssignment,
)
from analysis_pipeline.validator import Validator
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository


@pytest.fixture
def env(tmp_path):
    db = str(tmp_path / "v6.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b1", "书", "/tmp/b.txt")
    validator = Validator(repo, "b1", confidence_threshold=0.8)
    yield repo, validator
    repo.close()
    store.close()


def _raw(**overrides) -> dict:
    raw = {
        "block_summary": "摘要",
        "scenes": [],
        "dialogues": [
            {
                "segment_id": "ch0:p2:s0",
                "speaker_name": "张三",
                "confidence": 0.95,
                "tone": "",
            }
        ],
        "new_characters": [],
        "character_updates": [],
        "relationship_updates": [],
        "events": [],
        "facts": [],
    }
    raw.update(overrides)
    return raw


def _result(raw: dict) -> AnalysisResult:
    result = AnalysisResult(chunk_id="b:c0")
    result.block_summary = raw.get("block_summary", "")
    for item in raw.get("dialogues", []) or []:
        result.dialogues.append(
            SpeakerAssignment(
                segment_id=item["segment_id"],
                speaker_name=item.get("speaker_name", ""),
                confidence=item.get("confidence", 0.0),
            )
        )
    for item in raw.get("new_characters", []) or []:
        result.new_characters.append(
            NewCharacter(
                name=item["name"],
                aliases=item.get("aliases", []),
                role_type=item.get("role_type", "未知"),
            )
        )
    result.character_updates = raw.get("character_updates", [])
    result.events = raw.get("events", [])
    result.facts = raw.get("facts", [])
    return result


def _validate(validator, raw, known={"ch0:p2:s0"}):
    result = _result(raw)
    # 模拟 resolution：全名且置信度达标 → 建角色并归属
    from analysis_pipeline.resolution import is_full_name

    for assignment in result.dialogues:
        if (
            assignment.speaker_id is None
            and is_full_name(assignment.speaker_name)
            and assignment.confidence >= validator.confidence_threshold
        ):
            char = validator.repo.get_character_by_name(
                validator.book_id, assignment.speaker_name
            )
            cid = (
                char["id"]
                if char
                else validator.repo.get_or_create_character(
                    validator.book_id,
                    assignment.speaker_name,
                    canonical_name=assignment.speaker_name,
                )
            )
            assignment.speaker_id = cid
    return validator.validate(known, raw, result)


def test_ok_result(env):
    _repo, validator = env
    v = _validate(validator, _raw())
    assert v.ok and not v.failed
    assert v.confidence == 0.95


def test_invalid_json_failed(env):
    _repo, validator = env
    v = validator.validate({"ch0:p2:s0"}, None, AnalysisResult(chunk_id="b:c0"))
    assert v.failed
    assert any("JSON" in issue for issue in v.issues)


def test_missing_speaker_name_failed(env):
    _repo, validator = env
    raw = _raw(dialogues=[{"segment_id": "ch0:p2:s0", "confidence": 0.9}])
    v = _validate(validator, raw)
    assert v.failed
    assert any("speaker_name" in i for i in v.issues)


def test_invented_segment_id_failed(env):
    _repo, validator = env
    raw = _raw(dialogues=[{"segment_id": "seg_fake", "speaker_name": "张三", "confidence": 0.9}])
    v = _validate(validator, raw)
    assert v.failed
    assert any("伪造" in i for i in v.issues)


def test_duplicate_segment_failed(env):
    _repo, validator = env
    item = {"segment_id": "ch0:p2:s0", "speaker_name": "张三", "confidence": 0.9}
    v = _validate(validator, _raw(dialogues=[item, item]))
    assert v.failed
    assert any("重复" in i for i in v.issues)


def test_coverage_missing_failed(env):
    _repo, validator = env
    v = _validate(validator, _raw(), known={"ch0:p2:s0", "ch0:p3:s0"})
    assert v.failed
    assert any("覆盖缺失" in i for i in v.issues)


def test_speaker_id_not_exists_failed(env):
    repo, validator = env
    raw = _raw(dialogues=[{"segment_id": "ch0:p2:s0", "speaker_name": "张三", "confidence": 0.9}])
    result = _result(raw)
    result.dialogues[0].speaker_id = 99999
    v = validator.validate({"ch0:p2:s0"}, raw, result)
    assert v.failed
    assert any("speaker_id 不存在" in i for i in v.issues)


def test_low_confidence_status(env):
    _repo, validator = env
    raw = _raw(dialogues=[{"segment_id": "ch0:p2:s0", "speaker_name": "张三", "confidence": 0.6}])
    v = _validate(validator, raw)
    assert v.status == "low_confidence" and not v.failed
    assert v.confidence == 0.6


def test_unresolved_ratio_low_confidence(env):
    _repo, validator = env
    dialogues = [
        {"segment_id": "ch0:p2:s0", "speaker_name": "张三", "confidence": 0.95},
        {"segment_id": "ch0:p3:s0", "speaker_name": "未知", "confidence": 0.2},
        {"segment_id": "ch0:p4:s0", "speaker_name": "未知", "confidence": 0.2},
        {"segment_id": "ch0:p5:s0", "speaker_name": "未知", "confidence": 0.2},
    ]
    result = _result(_raw(dialogues=dialogues))
    v = validator.validate(
        {"ch0:p2:s0", "ch0:p3:s0", "ch0:p4:s0", "ch0:p5:s0"},
        _raw(dialogues=dialogues),
        result,
    )
    assert v.status == "low_confidence"


def test_unstable_character_id_failed(env):
    _repo, validator = env
    dialogues = [
        {"segment_id": "ch0:p2:s0", "speaker_name": "张三", "confidence": 0.9},
        {"segment_id": "ch0:p3:s0", "speaker_name": "张三", "confidence": 0.9},
    ]
    result = _result(_raw(dialogues=dialogues))
    result.dialogues[0].speaker_id = 1
    result.dialogues[1].speaker_id = 2
    v = validator.validate({"ch0:p2:s0", "ch0:p3:s0"}, _raw(dialogues=dialogues), result)
    assert v.failed
    assert any("ID 不稳定" in i for i in v.issues)


def test_unfounded_new_character_issue(env):
    _repo, validator = env
    raw = _raw(
        new_characters=[{"name": "少年", "role_type": "未知"}]
    )
    v = _validate(validator, raw)
    assert any("无依据新角色" in i for i in v.issues)


def test_state_conflict_unknown_update(env):
    _repo, validator = env
    raw = _raw(character_updates=[{"name": "不存在的人", "summary": "x"}])
    v = _validate(validator, raw)
    assert any("引用未知角色" in i for i in v.issues)


def test_declared_new_character_ok(env):
    _repo, validator = env
    raw = _raw(
        new_characters=[{"name": "玄真长老", "aliases": ["白袍老者"]}]
    )
    v = _validate(validator, raw)
    assert v.ok, v.issues


def test_issues_recorded_in_pipeline_history(tmp_path, monkeypatch):
    """失败校验应写入 processing_history（由 pipeline 集成层保证）。"""
    from services.analysis_service import AnalysisService
    import uuid

    db = str(tmp_path / "p6.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    f = tmp_path / "n.txt"
    f.write_text("第一章 测试\n\n张三说：“你好。”", encoding="utf-8")
    store.add_book(book_id, "t", str(f))

    # 打桩：返回非法 JSON → 全部 chunk failed
    def fake_post(url, json=None, headers=None, timeout=None):
        data = {"message": {"content": "这不是 JSON"}}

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

    service = AnalysisService.build(
        store, repo, {"llm_mode": "ollama"},
        chunk_target_size=200, chunk_min_size=100, chunk_max_size=400,
    )
    service.analyze_book(book_id)

    # P1-06 之后：校验失败的候选只留 attempt 与阶段记录，不进有效结果投影
    attempts = repo.list_attempts(book_id)
    assert attempts, "失败的候选也必须留档"
    assert all(a["verdict"] == "failed" for a in attempts)
    assert repo.list_effective(
        book_id,
        repo.get_book_identity(book_id)["current_revision_id"],
        repo.get_book_identity(book_id)["current_chunk_plan_id"],
    ) == [], "failed 不能成为有效结果"

    history = repo.get_processing_history(book_id, attempts[0]["chunk_id"])
    validate_stages = [h for h in history if h["stage"] == "validate"]
    assert validate_stages
    assert any(h["status"] == "failed" for h in validate_stages)
