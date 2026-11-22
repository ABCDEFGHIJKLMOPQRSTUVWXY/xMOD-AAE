# -*- coding: utf-8 -*-
"""M3 验收：Context Builder（组装完整性、预算分配顺序、overlap）。

P2-04 起预算语义变了：总预算先扣输出预留，再按「必要上下文 → 正文 → 弹性
上下文」分配；正文或必要部分超预算会抛 BudgetError，而不是把上下文清空。
"""
import pytest

from analysis_pipeline.budget import BudgetError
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


def _builder(**kwargs) -> ContextBuilder:
    # 这些用例断言的是分配算法本身，输出预留固定为 0。
    kwargs.setdefault("output_reserve_tokens", 0)
    return ContextBuilder(**kwargs)


def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") == 4
    assert estimate_tokens("你好世界", token_per_char=0.8) == 3
    assert estimate_tokens("abc", token_per_char=2.0) == 6


def test_assembly_completeness():
    chunks = _synthetic_chunks(3, size=60)
    builder = _builder(budget_tokens=1000, overlap_size=500)
    scene = SceneInfo(scene_id=7, location="村口", confidence=0.9)
    chars = [ActiveCharacter(character_id=1, name="李耀")]
    memory = ["李耀是主角", "铁柱是老铁匠"]
    dialogue = ["“你来了。”"]
    state = _full_state()

    win = builder.build(
        chunks, 1, state, scene, chars, dialogue, memory
    )
    assert win.chunk is chunks[1]
    assert win.previous_text == chunks[0].text
    assert win.next_text == chunks[2].text
    assert win.active_scene == scene
    assert win.active_scene.location == "村口"
    assert win.active_characters == chars
    assert win.narrative_state == state
    assert win.recent_dialogue == dialogue
    assert win.retrieved_memory == memory
    assert win.budget["estimated_prompt_tokens"] > 0


def test_defaults_empty_state():
    chunks = _synthetic_chunks(2, size=40)
    builder = _builder(budget_tokens=1000, overlap_size=500)
    win = builder.build(chunks, 0)
    assert isinstance(win.narrative_state, NarrativeState)
    assert win.active_characters == []
    assert win.retrieved_memory == []
    assert win.previous_text == ""
    assert win.next_text == chunks[1].text


def test_first_and_last_chunk():
    chunks = _synthetic_chunks(3, size=40)
    builder = _builder(budget_tokens=1000, overlap_size=500)
    first = builder.build(chunks, 0)
    last = builder.build(chunks, 2)
    assert first.previous_text == ""
    assert first.next_text == chunks[1].text
    assert last.next_text == ""
    assert last.previous_text == chunks[1].text


def test_budget_allocates_elastic_and_keeps_dialogue():
    """弹性额度：previous 1/2、next 1/4、memory 1/4；近期对白是必要部分，不丢。"""
    chunks = _synthetic_chunks(3, size=100)
    builder = _builder(budget_tokens=180, overlap_size=500)
    memory = ["记忆甲" * 10, "记忆乙" * 10, "记忆丙" * 10]  # 每条 30 字
    dialogue = ["对白一" * 10, "对白二" * 10]  # 每条 30 字 + 换行 = 61

    win = builder.build(chunks, 1, retrieved_memory=memory, recent_dialogue=dialogue)
    # 正文 100 + 必要 61 = 161；弹性 19 → prev 9 / next 4 / memory 6
    assert win.budget["elastic_tokens"] == 19
    assert win.retrieved_memory == [], "memory 在最后 1/4 额度内放不下，先丢"
    assert win.previous_text == chunks[0].text[-9:]
    assert win.next_text == chunks[2].text[:4]
    assert win.recent_dialogue == dialogue, "近期对白属于必要上下文，不能被清空"


def test_budget_keeps_all_when_fits():
    chunks = _synthetic_chunks(3, size=40)
    builder = _builder(budget_tokens=500, overlap_size=500)
    memory = ["记忆甲" * 10]
    dialogue = ["对白一" * 10]
    win = builder.build(chunks, 1, retrieved_memory=memory, recent_dialogue=dialogue)
    assert win.previous_text == chunks[0].text
    assert win.next_text == chunks[2].text
    assert win.retrieved_memory == memory
    assert win.recent_dialogue == dialogue


def test_chunk_alone_exceeds_budget_raises_instead_of_clearing():
    """旧实现会把 prev/next/memory/对白全清空；现在必须明确失败。"""
    chunks = _synthetic_chunks(3, size=100)
    builder = _builder(budget_tokens=80, overlap_size=500)
    with pytest.raises(BudgetError, match="请求超出预算"):
        builder.build(
            chunks,
            1,
            retrieved_memory=["记忆甲" * 10],
            recent_dialogue=["对白一" * 10],
        )


def test_required_context_alone_exceeds_budget():
    chunks = _synthetic_chunks(3, size=10)
    builder = _builder(budget_tokens=60, overlap_size=500)
    with pytest.raises(BudgetError):
        builder.build(chunks, 1, recent_dialogue=["对白" * 40])


def test_active_character_limit():
    chunks = _synthetic_chunks(2, size=40)
    builder = _builder(budget_tokens=1000, active_character_limit=20)
    chars = [ActiveCharacter(character_id=i, name=f"角色{i}") for i in range(30)]
    win = builder.build(chunks, 0, active_characters=chars)
    assert len(win.active_characters) == 20
    assert win.active_characters[0].character_id == 0
    assert win.active_characters[-1].character_id == 19


def test_manual_attributions_are_necessary_context():
    chunks = _synthetic_chunks(2, size=60)
    builder = _builder(budget_tokens=400, overlap_size=500)
    manual = ["ch0:p2:s1 必须保持 char_003"]
    win = builder.build(chunks, 0, manual_attributions=manual)
    assert win.manual_attributions == manual
    assert win.budget["necessary_tokens"] >= len(manual[0])


def test_real_novel_context():
    """在测试小说 A 的真实 chunk 上组装，验证 overlap 取自相邻 chunk 尾部。"""
    chunks = _chunks_for(CHAPTERS[:3])
    builder = _builder(budget_tokens=12000, overlap_size=500)
    win = builder.build(chunks, 1)
    assert win.previous_text == chunks[0].text[-500:]
    if len(chunks) > 2:
        assert win.next_text == chunks[2].text[:500]
