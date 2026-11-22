# -*- coding: utf-8 -*-
"""M3 验收：Context Builder（组装完整性、预算裁剪顺序、overlap）。"""
import pytest

from analysis_pipeline.context_builder import ContextBuilder, estimate_tokens
from analysis_pipeline.models import (
    ActiveCharacter,
    AnalysisChunk,
    NarrativeState,
    SceneInfo,
)
from tests.fixtures.test_novel_a import CHAPTERS
from tests.test_chunk_builder import _chunks_for


def _synthetic_chunks(count: int, size: int = 100) -> list[AnalysisChunk]:
    chunks = []
    for i in range(count):
        chunks.append(
            AnalysisChunk(
                chunk_id=f"b:c{i}",
                book_id="b",
                chapter_id=0,
                chapter_index=0,
                sequence=i,
                text="文" * size,
                global_start=i * (size + 2),
                global_end=i * (size + 2) + size,
            )
        )
    return chunks


def _full_state() -> NarrativeState:
    return NarrativeState(
        current_chapter=1,
        current_scene_id=7,
        active_characters=[1, 2],
        major_events=["归乡"],
        recent_summary="李耀回到村口",
        recent_dialogue=["“你来了。”", "“嗯。”"],
        important_facts=["李耀是主角"],
    )


def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") == 4
    assert estimate_tokens("你好世界", token_per_char=0.8) == 3
    assert estimate_tokens("abc", token_per_char=2.0) == 6


def test_assembly_completeness():
    chunks = _synthetic_chunks(3, size=60)
    builder = ContextBuilder(budget_tokens=1000, overlap_size=500)
    scene = SceneInfo(scene_id=7, location="村口", confidence=0.9)
    chars = [ActiveCharacter(character_id=1, name="李耀")]
    memory = ["李耀是主角", "铁柱是老铁匠"]
    dialogue = ["“你来了。”"]
    state = _full_state()

    win = builder.build(
        chunks, 1, state, scene, chars, dialogue, memory
    )
    assert win.chunk is chunks[1]
    # overlap：prev 为 chunk0 正文（< 500 → 整段），next 为 chunk2 正文
    assert win.previous_text == chunks[0].text
    assert win.next_text == chunks[2].text
    assert win.active_scene == scene
    assert win.active_scene.location == "村口"
    assert win.active_characters == chars
    assert win.narrative_state == state
    assert win.recent_dialogue == dialogue
    assert win.retrieved_memory == memory


def test_defaults_empty_state():
    chunks = _synthetic_chunks(2, size=40)
    builder = ContextBuilder(budget_tokens=1000, overlap_size=500)
    win = builder.build(chunks, 0)
    assert isinstance(win.narrative_state, NarrativeState)
    assert win.active_characters == []
    assert win.retrieved_memory == []
    assert win.previous_text == ""
    assert win.next_text == chunks[1].text


def test_first_and_last_chunk():
    chunks = _synthetic_chunks(3, size=40)
    builder = ContextBuilder(budget_tokens=1000, overlap_size=500)
    first = builder.build(chunks, 0)
    last = builder.build(chunks, 2)
    assert first.previous_text == ""
    assert first.next_text == chunks[1].text
    assert last.next_text == ""
    assert last.previous_text == chunks[1].text


def test_budget_trim_order():
    """超预算裁剪顺序：memory 全丢 → prev 保留近端 → next 保留近端 → 对白丢旧。"""
    chunks = _synthetic_chunks(3, size=100)
    builder = ContextBuilder(budget_tokens=150, overlap_size=500)
    memory = ["记忆甲" * 10, "记忆乙" * 10, "记忆丙" * 10]  # 每条 30 字
    dialogue = ["对白一" * 10, "对白二" * 10]  # 每条 20 字

    win = builder.build(chunks, 1, retrieved_memory=memory, recent_dialogue=dialogue)
    assert win.retrieved_memory == [], "memory 应优先被丢弃"
    # prev 保留近端 25 字（预算 150 - 正文 100 = 50，一半分给 prev）
    assert win.previous_text == chunks[0].text[-25:]
    # next 保留近端 12 字（50 的四分之一）
    assert win.next_text == chunks[2].text[:12]
    assert win.recent_dialogue == [], "对白在上下文后仍超预算 → 全丢"


def test_budget_keeps_all_when_fits():
    chunks = _synthetic_chunks(3, size=40)
    builder = ContextBuilder(budget_tokens=500, overlap_size=500)
    memory = ["记忆甲" * 10]
    dialogue = ["对白一" * 10]
    win = builder.build(chunks, 1, retrieved_memory=memory, recent_dialogue=dialogue)
    assert win.previous_text == chunks[0].text
    assert win.next_text == chunks[2].text
    assert win.retrieved_memory == memory
    assert win.recent_dialogue == dialogue


def test_chunk_alone_exceeds_budget():
    chunks = _synthetic_chunks(3, size=100)
    builder = ContextBuilder(budget_tokens=80, overlap_size=500)
    win = builder.build(
        chunks,
        1,
        retrieved_memory=["记忆甲" * 10],
        recent_dialogue=["对白一" * 10],
    )
    assert win.previous_text == ""
    assert win.next_text == ""
    assert win.retrieved_memory == []
    assert win.recent_dialogue == []
    assert win.chunk.text == chunks[1].text


def test_active_character_limit():
    chunks = _synthetic_chunks(2, size=40)
    builder = ContextBuilder(budget_tokens=1000, active_character_limit=20)
    chars = [ActiveCharacter(character_id=i, name=f"角色{i}") for i in range(30)]
    win = builder.build(chunks, 0, active_characters=chars)
    assert len(win.active_characters) == 20
    assert win.active_characters[0].character_id == 0
    assert win.active_characters[-1].character_id == 19


def test_real_novel_context():
    """在测试小说 A 的真实 chunk 上组装，验证 overlap 取自相邻 chunk 尾部。"""
    chunks = _chunks_for(CHAPTERS[:3])
    builder = ContextBuilder(budget_tokens=2000, overlap_size=500)
    win = builder.build(chunks, 1)
    assert win.previous_text == chunks[0].text[-500:]
    if len(chunks) > 2:
        assert win.next_text == chunks[2].text[:500]
