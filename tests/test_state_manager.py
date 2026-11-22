# -*- coding: utf-8 -*-
"""M7 验收：Narrative State（跨 chunk 连续、活跃角色滚动、持久化与恢复、
events/facts/relationships/character_states 落库）。"""
import pytest

from analysis_pipeline.context_builder import ContextBuilder
from analysis_pipeline.models import (
    AnalysisChunk,
    AnalysisResult,
    NarrativeState,
    NewCharacter,
    SceneInfo,
    SpeakerAssignment,
)
from analysis_pipeline.state_manager import StateManager
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository


@pytest.fixture
def env(tmp_path):
    db = str(tmp_path / "s7.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b1", "书", "/tmp/b.txt")
    yield repo, StateManager(repo, "b1")
    repo.close()
    store.close()


def _chunk(seq: int, chapter_index: int = 0, text: str = "正文。") -> AnalysisChunk:
    return AnalysisChunk(
        chunk_id=f"b1:c{seq}",
        book_id="b1",
        chapter_id=1,
        chapter_index=chapter_index,
        sequence=seq,
        text=text,
        global_start=0,
        global_end=len(text),
    )


def _result(
    seq: int,
    summary: str = "测试摘要",
    speakers: list[str] | None = None,
    events: list[str] | None = None,
    facts: list[str] | None = None,
) -> AnalysisResult:
    speakers = speakers or []
    result = AnalysisResult(chunk_id=f"b1:c{seq}", block_summary=summary)
    for name in speakers:
        result.dialogues.append(
            SpeakerAssignment(
                segment_id=f"ch0:p{seq}:s0",
                speaker_name=name,
                confidence=0.95,
                text=f"「{name}」的台词",
            )
        )
    result.events = list(events or [])
    result.facts = list(facts or [])
    return result


def test_update_rolls_state(env):
    repo, sm = env
    cid_a = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    cid_b = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    result = _result(0, speakers=["李耀", "丁铃铛"], events=["归乡"], facts=["李耀是主角"])
    result.dialogues[0].speaker_id = cid_a
    result.dialogues[1].speaker_id = cid_b

    builder = ContextBuilder(budget_tokens=2000)
    context = builder.build([_chunk(0)], 0, narrative_state=NarrativeState())
    state = sm.update(_chunk(0), context, result)

    assert state.current_chapter == 0
    assert state.recent_summary == "测试摘要"
    assert set(state.active_characters) == {cid_a, cid_b}
    assert state.major_events == ["归乡"]
    assert state.important_facts == ["李耀是主角"]
    assert state.recent_dialogue == ["「李耀」的台词", "「丁铃铛」的台词"]


def test_state_continuity_across_chunks(env):
    repo, sm = env
    cid_a = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    cid_b = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    builder = ContextBuilder(budget_tokens=2000)

    # chunk 0：丁铃铛说话
    r0 = _result(0, speakers=["丁铃铛"])
    r0.dialogues[0].speaker_id = cid_b
    ctx0 = builder.build([_chunk(0)], 0, narrative_state=NarrativeState())
    s0 = sm.update(_chunk(0), ctx0, r0)
    sm.persist("b1:c0", s0)

    # chunk 1：加载恢复的状态 → 活跃角色应包含丁铃铛
    state1 = StateManager.load_state(repo, "b1")
    assert cid_b in state1.active_characters

    r1 = _result(1, speakers=["李耀"])
    r1.dialogues[0].speaker_id = cid_a
    ctx1 = builder.build([_chunk(1)], 0, narrative_state=state1)
    s1 = sm.update(_chunk(1), ctx1, r1)
    # 活跃角色滚动：新说话人入列，旧的保留
    assert cid_b in s1.active_characters and cid_a in s1.active_characters
    assert s1.active_characters[-1] == cid_a


def test_active_characters_capped(env):
    repo, sm = env
    ids = []
    for i in range(30):
        ids.append(repo.get_or_create_character("b1", f"角色{i}", canonical_name=f"角色{i}"))
    result = _result(0, speakers=[f"角色{i}" for i in range(30)])
    for assignment, cid in zip(result.dialogues, ids):
        assignment.speaker_id = cid
    builder = ContextBuilder(budget_tokens=2000)
    context = builder.build([_chunk(0)], 0, narrative_state=NarrativeState())
    state = sm.update(_chunk(0), context, result)
    assert len(state.active_characters) == 20
    assert state.active_characters[-1] == ids[-1]


def test_state_persistence_and_recovery(env):
    repo, sm = env
    state = NarrativeState(
        current_chapter=2,
        current_scene_id=7,
        active_characters=[1, 2],
        major_events=["事件A"],
        recent_summary="摘要B",
        recent_dialogue=["台词C"],
        important_facts=["事实D"],
    )
    sm.persist("b1:c5", state)
    loaded = StateManager.load_state(repo, "b1")
    assert loaded.current_chapter == 2
    assert loaded.current_scene_id == 7
    assert loaded.active_characters == [1, 2]
    assert loaded.major_events == ["事件A"]
    assert loaded.recent_summary == "摘要B"
    assert loaded.recent_dialogue == ["台词C"]
    assert loaded.important_facts == ["事实D"]


def test_apply_result_to_kb(env):
    repo, sm = env
    a = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    b = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    result = AnalysisResult(chunk_id="b1:c0")
    result.facts = ["李耀是天玄门弟子"]
    result.events = ["李耀归乡"]
    result.relationship_updates = [
        {
            "character_a": "李耀",
            "character_b": "丁铃铛",
            "relationship_type": "恋人",
            "status": "相认",
            "confidence": 0.9,
        }
    ]
    result.character_updates = [
        {"name": "李耀", "speaking_style": "沉稳", "summary": "修真少年"}
    ]
    sm.apply_result_to_kb(_chunk(0), result)

    memory = {m["content"] for m in repo.get_memory_items("b1")}
    assert "李耀是天玄门弟子" in memory
    assert "李耀归乡" in memory

    rels = repo.get_relationships("b1")
    assert len(rels) == 1
    assert rels[0]["relationship_type"] == "恋人"
    assert {rels[0]["character_a"], rels[0]["character_b"]} == {a, b}

    states = repo.get_character_states("b1")
    assert len(states) >= 2  # speaking_style + summary
    assert repo.get_character(a)["speaking_style"] == "沉稳"

    # 重复落库去重：facts 不重复
    sm.apply_result_to_kb(_chunk(0), result)
    memory2 = [m for m in repo.get_memory_items("b1") if m["content"] == "李耀是天玄门弟子"]
    assert len(memory2) == 1


def test_unknown_names_in_kb_skipped(env):
    repo, sm = env
    result = AnalysisResult(chunk_id="b1:c0")
    result.relationship_updates = [
        {"character_a": "不存在", "character_b": "李耀", "relationship_type": "x"}
    ]
    result.character_updates = [{"name": "不存在", "summary": "x"}]
    sm.apply_result_to_kb(_chunk(0), result)
    assert repo.get_relationships("b1") == []
