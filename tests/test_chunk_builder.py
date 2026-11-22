# -*- coding: utf-8 -*-
"""M2 验收：语义切分（优先级、min/target/max、overlap、跨 Chunk、场景切换）。"""
import re

import pytest

from analysis_pipeline import scene_detector
from analysis_pipeline.chunk_builder import (
    ParagraphUnit,
    _best_boundary,
    build_chunks,
    previous_context_text,
    next_context_text,
)
from analysis_pipeline.pipeline import AnalysisPipeline
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository
from text_processor.chapter import split as split_chapters
from text_processor.dialogue import extract_spans
from tests.fixtures.test_novel_a import CHAPTERS, FULL_TEXT

_PARA_SPLIT_RE = re.compile(r"\n\s*\n")

PARAMS = dict(target=120, min_size=60, max_size=300)


def _units(chapters) -> list[ParagraphUnit]:
    """把 fixture 章节转成 ParagraphUnit（含标题行段落，全局偏移连续）。"""
    units: list[ParagraphUnit] = []
    cursor = 0
    for ch_idx, chapter in enumerate(chapters):
        para_counter = 0
        for raw_p in _PARA_SPLIT_RE.split(chapter.content):
            stripped = raw_p.strip()
            if len(stripped) < 5:
                continue
            segs = extract_spans(stripped)
            is_dialogue = any(s.is_dialogue for s in segs)
            units.append(
                ParagraphUnit(
                    text=stripped,
                    global_start=cursor,
                    global_end=cursor + len(stripped),
                    chapter_index=ch_idx,
                    para_index=para_counter,
                    is_dialogue=is_dialogue,
                )
            )
            cursor += len(stripped) + 2
            para_counter += 1
    return units


def _synthetic(texts: list[str], chapter_index: int = 0) -> list[ParagraphUnit]:
    units = []
    cursor = 0
    for i, text in enumerate(texts):
        units.append(
            ParagraphUnit(
                text=text,
                global_start=cursor,
                global_end=cursor + len(text),
                chapter_index=chapter_index,
                para_index=i,
                is_dialogue=text.startswith("“") or "：“" in text,
            )
        )
        cursor += len(text) + 2
    return units


def _chunks_for(chapters, **params):
    return build_chunks(_units(chapters), **{**PARAMS, **params})


# ── min_size（§8 软下限；此前全链未被读取）────────────────────────
def test_min_size_lifts_undersized_chunk_toward_floor():
    """块长低于 min_size 时应向后吃进段落，把块拉到下限附近。"""
    units = _synthetic(["甲" * 30] * 10)
    # target=40 → 窗口首选切点只累积 2 段（30+2+30=62），低于 min=90；
    # max=300 允许继续吃到 3 段（94），因此首块应 >= 90 而非停在 62。
    chunks = build_chunks(
        units, [], target=40, min_size=90, max_size=300
    )
    assert len(chunks) >= 2, "不应把所有段落塞进一个 chunk"
    assert len(chunks[0].text) >= 90, f"首块仅 {len(chunks[0].text)} 字"
    assert len(chunks[0].text) <= 300
    # 正文有序且不重叠（相邻 chunk 间的段间 "\n\n" 属分隔符，不计入正文区间）
    assert chunks[0].global_start == units[0].global_start
    for a, b in zip(chunks, chunks[1:]):
        assert a.global_end <= b.global_start, "chunk 正文区间出现重叠"
    assert chunks[-1].global_end == units[-1].global_end


def test_min_size_never_exceeds_max_size():
    """min_size 拉伸不得突破 max 硬上限。"""
    units = _synthetic(["甲" * 30] * 6)
    chunks = build_chunks(units, [], target=40, min_size=250, max_size=100)
    assert chunks
    for c in chunks:
        assert len(c.text) <= 100, f"块长 {len(c.text)} 超过 max=100"


def test_min_size_does_not_cross_chapter_boundary():
    """min_size 是软下限，绝不覆盖章节边界（优先级 1）。"""
    ch0 = ["甲" * 20] * 3
    ch1 = ["乙" * 20] * 3
    units = _synthetic(ch0, chapter_index=0) + [
        ParagraphUnit(
            text=text,
            global_start=1000 + i * 22,
            global_end=1020 + i * 22,
            chapter_index=1,
            para_index=i,
        )
        for i, text in enumerate(ch1)
    ]
    chunks = build_chunks(units, [], target=30, min_size=500, max_size=1000)
    # 第一章仅 60 字，远低于 min=500，但不得把第二章并进来
    first = chunks[0]
    assert first.chapter_index == 0
    assert first.global_end <= units[2].global_end
    # 没有任何 chunk 同时覆盖两章
    for c in chunks:
        covered = {
            u.chapter_index
            for u in units
            if c.global_start <= u.global_start < c.global_end
        }
        assert len(covered) <= 1, f"{c.chunk_id} 跨越了章节: {covered}"


def test_min_size_does_not_cross_scene_boundary():
    """min_size 不得跨越高置信度场景边界（优先级 2）。"""
    from analysis_pipeline.scene_detector import SceneBoundary

    units = _synthetic(["甲" * 30] * 8)
    scenes = [SceneBoundary(units[4].global_start, 0, 4, confidence=0.9)]
    chunks = build_chunks(
        units, scenes, target=40, min_size=200, max_size=400
    )

    def same_chunk(a, b) -> bool:
        return any(
            c.global_start <= a.global_start < c.global_end
            and c.global_start <= b.global_start < c.global_end
            for c in chunks
        )

    assert not same_chunk(units[3], units[4]), "场景边界被 min_size 扩展越过了"


def test_min_size_zero_keeps_target_only_behavior():
    """min_size=0 时行为退化为纯 target 切分（软下限关闭）。"""
    units = _synthetic(["甲" * 30] * 8)
    with_min = build_chunks(units, [], target=40, min_size=90, max_size=300)
    without = build_chunks(units, [], target=40, min_size=0, max_size=300)
    assert len(without) >= len(with_min)
    for c in without:
        assert len(c.text) <= 300



# ── 切分优先级 ────────────────────────────────────────────────────
def test_best_boundary_priority_order():
    """章节 > 场景 > 对白组结束 > 普通段落。"""
    units = _synthetic(
        [
            "他站在门口，风很大。",       # 0 旁白
            "“我们走吧。”",              # 1 对白
            "“再等等。”",                # 2 对白
            "李四点点头。",               # 3 旁白
            "翌日清晨，两人来到大殿。",   # 4 场景边界
            "“开始吧。”",                # 5 对白
            "第五行。",                   # 6
            "第六行。",                   # 7
        ]
    )
    scene_offsets = {units[4].global_start}
    # 无场景/章节点：取最高优先级（对白→旁白转换，idx 2），同优先级取最右
    b = _best_boundary(units, set(), 0, 4)
    assert b.split_after == 2 and b.priority == 2
    # 场景边界在窗口内：优先于对白转换（idx 4）
    b = _best_boundary(units, scene_offsets, 0, 6)
    assert b.split_after == 3 and b.priority == 3
    # 同优先级取最右
    b = _best_boundary(units, set(), 0, 7)
    assert b.split_after == 5  # idx5（对白→旁白）比 idx2 更右


def test_chapter_boundary_priority():
    chapters = CHAPTERS[:2]  # 第一章 + 第二章
    chunks = _chunks_for(chapters)
    # 章节边界是最高优先级：任何 chunk 不得跨章
    ch2_offset = _units(chapters)[len(_units(CHAPTERS[:1]))].global_start
    for chunk in chunks:
        assert not (chunk.global_start < ch2_offset < chunk.global_end), (
            f"chunk 跨越章节边界: {chunk.global_start}..{chunk.global_end}"
        )


def test_scene_boundary_priority():
    """场景边界（高置信度）在窗口内优先于对白转换。"""
    units = _synthetic(
        [
            "“你来了。”",
            "“嗯。”",
            "张三说：“快走。”",
            "李四跟了上去。",
            "翌日清晨，两人来到大殿前。",
            "“开始吧。”",
            "“好。”",
            "“出发。”",
            "“走了。”",
            "众人离开。",
        ]
    )
    boundaries = scene_detector.detect(units)
    high = [b for b in boundaries if b.confidence >= 0.6]
    assert any(b.para_index == 4 for b in high)
    # 长度口径 = _make_chunk 实际拼接文本（含段间 "\n\n"）：
    # idx0..2 = 6+2+4+2+9 = 23（>=target 60? 否），加 idx3 为 33，
    # 加 idx4 为 47 > max 40 → 窗口 [0,4)，场景边界落在 2|3 之间。
    chunks = build_chunks(
        units, boundaries, target=60, min_size=30, max_size=40, book_id="b"
    )
    # 场景边界段（idx4）不得与 idx3 同 chunk
    chunk4 = next(
        c for c in chunks if c.global_start <= units[4].global_start < c.global_end
    )
    assert not (chunk4.global_start <= units[3].global_start < chunk4.global_end)
    # 块按场景边界切：{0,1,2} | {3..7} | {8,9}；每块均跨不过场景边界
    assert len(chunks) == 3


def test_low_confidence_scene_mark_does_not_split():
    """低置信度标记（< 阈值）不参与切分。"""
    from analysis_pipeline.scene_detector import SceneBoundary

    units = _synthetic(["a" * 30] * 9, chapter_index=0)
    low = [SceneBoundary(units[3].global_start, 0, 3, confidence=0.5)]
    high = [SceneBoundary(units[3].global_start, 0, 3, confidence=0.7)]
    chunks_lo = build_chunks(units, low, target=200, min_size=100, max_size=300)
    chunks_hi = build_chunks(units, high, target=200, min_size=100, max_size=300)

    def same_chunk(chunks, a, b):
        for c in chunks:
            has_a = c.global_start <= a.global_start < c.global_end
            has_b = c.global_start <= b.global_start < c.global_end
            if has_a and has_b:
                return True
        return False

    # 低置信度：场景边界被忽略，单元 2 与 3 可同 chunk
    assert same_chunk(chunks_lo, units[2], units[3])
    # 高置信度：边界切在单元 2 与 3 之间（场景内单元 3、4 保持同 chunk）
    assert not same_chunk(chunks_hi, units[2], units[3])
    assert same_chunk(chunks_hi, units[3], units[4])
    assert len(chunks_hi) == 2


# ── min / target / max 边界 ────────────────────────────────────────
def test_max_is_hard_limit():
    paras = ["这是第%d个段落，内容足够长，用来测试硬上限。" % i for i in range(40)]
    chunks = build_chunks(_synthetic(paras), target=100, min_size=50, max_size=150)
    for chunk in chunks:
        assert len(chunk.text) <= 150
    assert len(chunks) >= 2


def test_forced_small_tail_allowed():
    paras = ["段落" * 20] * 3  # 60 chars each
    chunks = build_chunks(_synthetic(paras), target=100, min_size=50, max_size=70)
    assert len(chunks) == 3
    assert all(len(c.text) <= 70 for c in chunks)


def test_oversized_paragraph_sentence_split():
    sentences = ["第%d句内容。" % i for i in range(120)]
    text = "".join(sentences)
    units = _synthetic([text])
    chunks = build_chunks(units, target=100, min_size=50, max_size=200)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk.text) <= 200
    # 拼接还原
    assert "".join(c.text for c in chunks) == text


def test_oversized_paragraph_hard_split():
    text = "无" * 700  # 无句读
    units = _synthetic([text])
    chunks = build_chunks(units, target=100, min_size=50, max_size=300)
    assert len(chunks) == 3
    assert all(len(c.text) <= 300 for c in chunks)
    assert "".join(c.text for c in chunks) == text


# ── 全局偏移连续性 / 还原 / overlap ────────────────────────────────
def test_global_offsets_disjoint_and_reconstruct():
    chapters = CHAPTERS[:5]
    units = _units(chapters)
    chunks = _chunks_for(chapters)
    assert len(chunks) >= 2
    prev_end = -1
    for chunk in chunks:
        assert chunk.global_start >= prev_end, "chunk 区间重叠"
        prev_end = chunk.global_end
    # 正文拼接（按段间 \n\n 分隔）完整还原输入
    assert "\n\n".join(c.text for c in chunks) == "\n\n".join(
        u.text for u in units
    )
    # 每段全局区间还原原文
    for unit in units:
        assert FULL_TEXT[unit.global_start : unit.global_end] == unit.text


def test_overlap_context_text():
    chunks = _chunks_for(CHAPTERS[:5])
    prev = previous_context_text(chunks, 1, 20)
    assert prev == chunks[0].text[-20:]
    assert previous_context_text(chunks, 0, 20) == ""
    assert previous_context_text(chunks, 1, 10**6) == chunks[0].text
    assert previous_context_text(chunks, 1, 0) == ""
    nxt = next_context_text(chunks, 0, 20)
    assert nxt == chunks[1].text[:20]
    assert next_context_text(chunks, len(chunks) - 1, 20) == ""


def test_overlap_not_double_counted():
    """overlap 属于前一 chunk 正文：区间不重叠且不重复计入统计。"""
    chapters = CHAPTERS[:5]
    chunks = _chunks_for(chapters)
    for i in range(1, len(chunks)):
        overlap = previous_context_text(chunks, i, 50)
        if overlap:
            prev_text = chunks[i - 1].text
            assert overlap == prev_text[-50:]
            # 统计去重：overlap 起始位置在上一 chunk 的正文区间内
            assert chunks[i - 1].global_start <= (
                chunks[i - 1].global_end - len(overlap)
            )


# ── case 4：跨 Chunk 对白不丢失 ────────────────────────────────────
def test_case4_cross_chunk_dialogue():
    chapters = CHAPTERS[3:5]  # 第四章 + 第五章
    chunks = _chunks_for(chapters)
    chunk4 = next(c for c in chunks if "你真的要走吗？" in c.text)
    chunk5 = next(c for c in chunks if "那就算了。" in c.text)
    assert chunk4.chunk_id != chunk5.chunk_id, "两句话应分属不同 chunk"
    # overlap 提供跨 chunk 上下文
    idx5 = chunks.index(chunk5)
    context = previous_context_text(chunks, idx5, 500)
    assert "你真的要走吗？" in context
    assert "那就算了。" not in context


# ── case 6：场景切换处切分（真实检测器）────────────────────────────
def test_scene_detector_on_novel():
    units = _units(CHAPTERS[1:3])  # 第二章(index 0) + 第三章(index 1)
    boundaries = scene_detector.detect(units)
    # 第三章首段「翌日清晨，天玄门大殿之上」→ 高置信度场景边界
    ch3_first = next(
        u for u in units if u.chapter_index == 1 and u.para_index == 1
    )
    hits = [b for b in boundaries if b.global_offset == ch3_first.global_start]
    assert hits and hits[0].confidence >= 0.6
    assert hits[0].location == "大殿"


# ── pipeline 骨架（repo 通路）──────────────────────────────────────
@pytest.fixture
def repo_store(tmp_path):
    db = str(tmp_path / "store.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    yield store, repo
    repo.close()
    store.close()


def _parse_book(text: str) -> list[dict]:
    chapters = []
    for title, content in split_chapters(text):
        paragraphs = []
        for raw_p in _PARA_SPLIT_RE.split(content):
            stripped = raw_p.strip()
            if len(stripped) >= 5:
                segs = extract_spans(stripped)
                paragraphs.append(
                    {
                        "text": stripped,
                        "segments": [
                            {
                                "text": s.text,
                                "start": s.start,
                                "end": s.end,
                                "is_dialogue": s.is_dialogue,
                                "speaker": s.speaker,
                            }
                            for s in segs
                        ],
                    }
                )
        chapters.append({"title": title, "content": content, "paragraphs": paragraphs})
    return chapters


def test_pipeline_build_chunks_from_repo(repo_store, test_novel):
    store, repo = repo_store
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    repo.sync_book_structure("n1", _parse_book(test_novel))

    pipeline = AnalysisPipeline(
        repo,
        chunk_target_size=200,
        chunk_min_size=100,
        chunk_max_size=400,
    )
    chunks = pipeline.build_chunks("n1")
    assert len(chunks) >= 2
    for chunk in chunks:
        assert chunk.book_id == "n1"
        assert chunk.chunk_id.startswith("n1:c")
        assert chunk.sequence == int(chunk.chunk_id.split(":c")[1])
        assert chunk.chapter_index >= 0
        assert chunk.global_start < chunk.global_end
    # 正文还原
    assert "\n\n".join(c.text for c in chunks) == test_novel

    # 跨 chunk 的 case4 对白由 overlap 提供上下文
    chunk5 = next(c for c in chunks if "那就算了。" in c.text)
    context = previous_context_text(chunks, chunks.index(chunk5), 500)
    assert "你真的要走吗？" in context


def test_pipeline_chunk_scene_ids(repo_store, test_novel):
    store, repo = repo_store
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    repo.sync_book_structure("n1", _parse_book(test_novel))
    pipeline = AnalysisPipeline(repo, chunk_target_size=150, chunk_min_size=80, chunk_max_size=300)
    chunks = pipeline.build_chunks("n1")
    assert any(c.scene_ids for c in chunks), "应至少有一个 chunk 关联场景"
