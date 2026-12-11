# -*- coding: utf-8 -*-
"""语义切分（参考文档 §8）。

切分优先级（在同一窗口内选最优切点）：
  1. 章节边界（chapter 变化）
  2. 场景边界（SceneBoundary，confidence >= 阈值）
  3. 对话组结束边界（对白 ↔ 旁白转换）
  4. 段落边界（含连续对白中间 —— 优先级最低，避免拆散对话组）
  5. 句子边界（单段超过 max 时在句末切）
  6. 硬字符边界（无句读可依时按 max 硬切）

min/target/max 语义：max 为硬上限；min/target 为软目标，
被 max 强制时允许低于 min。overlap 只作上下文（ContextWindow 的
previous/next），正文区间 global_start/global_end 互不重叠，
overlap 文本不重复计入统计。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from analysis_pipeline.models import AnalysisChunk

_DEFAULT_TARGET = 5000
_DEFAULT_MIN = 3000
_DEFAULT_MAX = 6500

_SENTENCE_END_RE = re.compile(r"[。！？…；;!?]+")
_DIALOGUE_END_RE = re.compile(r"[”」』\"']$")


@dataclass
class ParagraphUnit:
    """切分的基本单位：一个段落（含全局区间与对话标记）。"""

    text: str
    global_start: int
    global_end: int
    chapter_index: int
    para_index: int
    is_dialogue: bool = False


@dataclass
class ChunkBoundary:
    """窗口内的候选切点信息（供优先级选择）。"""

    split_after: int  # 切在该段之后
    priority: int
    reason: str = ""


def _boundary_priority(
    paragraphs: list[ParagraphUnit],
    scene_offsets: set[int],
    idx: int,
) -> ChunkBoundary:
    """计算段落 idx 与 idx+1 之间切点的优先级（越大越优先）。"""
    left = paragraphs[idx]
    right = paragraphs[idx + 1]
    if left.chapter_index != right.chapter_index:
        return ChunkBoundary(idx, 4, "chapter")
    if right.global_start in scene_offsets:
        return ChunkBoundary(idx, 3, "scene")
    if left.is_dialogue != right.is_dialogue:
        return ChunkBoundary(idx, 2, "dialogue-transition")
    return ChunkBoundary(idx, 1, "paragraph")


def _best_boundary(
    paragraphs: list[ParagraphUnit],
    scene_offsets: set[int],
    lo: int,
    hi: int,
) -> ChunkBoundary:
    """在 [lo, hi-1] 的段落间隙中选择最优切点。

    优先级最高者获胜；同优先级时：
    - 强边界（章节/场景，优先级 >= 3）：取最早 —— 保持章节/场景原子性，
      避免后续章节边界把多个章节并进同一 chunk；
    - 弱边界（对白转换/段落，优先级 <= 2）：取最右 —— 尽量贴近 target。
    """
    best: ChunkBoundary | None = None
    for idx in range(lo, hi):
        candidate = _boundary_priority(paragraphs, scene_offsets, idx)
        if best is None:
            best = candidate
        elif candidate.priority > best.priority:
            best = candidate
        elif candidate.priority == best.priority:
            if candidate.priority >= 3:
                if idx < best.split_after:
                    best = candidate
            elif idx > best.split_after:
                best = candidate
    assert best is not None
    return best


def _split_oversized_paragraph(
    para: ParagraphUnit, max_size: int
) -> list[ParagraphUnit]:
    """把超过 max 的单段按句子边界拆成多段（无句读时硬切）。"""
    if len(para.text) <= max_size:
        return [para]
    text = para.text
    pieces: list[tuple[int, int]] = []
    cursor = 0
    while len(text) - cursor > max_size:
        window = text[cursor : cursor + max_size]
        matches = list(_SENTENCE_END_RE.finditer(window))
        if matches:
            cut = matches[-1].end()
        else:
            cut = max_size
        pieces.append((cursor, cursor + cut))
        cursor += cut
    pieces.append((cursor, len(text)))

    result: list[ParagraphUnit] = []
    for rel_start, rel_end in pieces:
        result.append(
            ParagraphUnit(
                text=text[rel_start:rel_end],
                global_start=para.global_start + rel_start,
                global_end=para.global_start + rel_end,
                chapter_index=para.chapter_index,
                para_index=para.para_index,
                is_dialogue=para.is_dialogue,
            )
        )
    return result


def previous_context_text(
    chunks: list[AnalysisChunk], index: int, overlap_size: int
) -> str:
    """返回 chunks[index] 的前文 overlap（chunks[index-1] 正文尾部）。

    overlap 仅作上下文：其区间属于前一 chunk 的正文，
    不会再次计入本 chunk 的正文统计。
    """
    if index <= 0 or overlap_size <= 0:
        return ""
    prev_text = chunks[index - 1].text
    if len(prev_text) <= overlap_size:
        return prev_text
    return prev_text[-overlap_size:]


def next_context_text(
    chunks: list[AnalysisChunk], index: int, overlap_size: int
) -> str:
    """返回 chunks[index] 的后文 overlap（chunks[index+1] 正文开头）。"""
    if index >= len(chunks) - 1 or overlap_size <= 0:
        return ""
    next_text = chunks[index + 1].text
    if len(next_text) <= overlap_size:
        return next_text
    return next_text[:overlap_size]


def build_chunks(
    paragraphs: list[ParagraphUnit],
    scene_boundaries: list | None = None,
    *,
    book_id: str = "",
    target: int = _DEFAULT_TARGET,
    min_size: int = _DEFAULT_MIN,
    max_size: int = _DEFAULT_MAX,
    scene_confidence_threshold: float = 0.6,
) -> list[AnalysisChunk]:
    """按优先级语义切分，返回 AnalysisChunk 列表（正文不重叠）。"""
    if not paragraphs:
        return []

    units: list[ParagraphUnit] = []
    for para in paragraphs:
        units.extend(_split_oversized_paragraph(para, max_size))

    scene_offsets = {
        b.global_offset
        for b in (scene_boundaries or [])
        if b.confidence >= scene_confidence_threshold
    }
    scene_order = [
        b.global_offset
        for b in (scene_boundaries or [])
        if b.confidence >= scene_confidence_threshold
    ]

    # 归一化：min 是「软下限」，允许高于 target（否则形同不存在），但不得
    # 越过 max 硬上限——钳到 max 而非 target。
    max_size = max(1, int(max_size))
    min_size = max(0, min(int(min_size), max_size))

    chunks: list[AnalysisChunk] = []
    i = 0
    n = len(units)
    sequence = 0
    while i < n:
        # ── 窗口：至少累积到 target，除非撞上 max 上限 ────────────
        # 长度口径与 _make_chunk 一致：段落文本 + 段间 "\n\n" 分隔符，
        # 否则 max_size 会低估实际送进 LLM 的正文长度。
        j = i
        length = 0
        while j < n:
            para_len = len(units[j].text) + (2 if j > i else 0)
            if length + para_len > max_size and j > i:
                break
            length += para_len
            j += 1
            if length >= target:
                break
        if j >= n:
            break

        if j - 1 == i:
            split_after = i  # 窗口内仅一段：只能在段后切
        else:
            boundary = _best_boundary(units, scene_offsets, i, j - 1)
            split_after = boundary.split_after

        # ── min_size：块长低于下限时向后扩展（不越过 max / 强边界）──
        # 此前 min_size 全链未被读取（软下限形同不存在）。
        split_after = _extend_for_min_size(
            units, i, split_after, j, max_size, min_size, scene_offsets
        )

        chunk_units = units[i : split_after + 1]
        chunks.append(
            _make_chunk(chunk_units, book_id, sequence, scene_order)
        )
        sequence += 1
        i = split_after + 1

    if i < n:
        chunks.append(_make_chunk(units[i:], book_id, sequence, scene_order))

    return chunks


def _extend_for_min_size(
    units: list[ParagraphUnit],
    start: int,
    split_after: int,
    window_end: int,
    max_size: int,
    min_size: int,
    scene_offsets: set[int],
) -> int:
    """块长 < min_size 时，沿段落边界向后扩展到下限附近。

    §8 把 min/target/max 定义为软约束区间：低于 min 的块会削弱上下文，
    因此优先额外吃进后续段落（可越过 target，但绝不越过 max）。
    min 只是**软**下限，绝不覆盖切分优先级——遇到章节边界或高置信度场景
    边界立即停止（`_boundary_priority` 中章节为 4、场景为 3，数值越大越
    优先），否则会把两章/两场景并进同一 chunk。仍未达下限时（章节本身
    过短 / 剩余段落不足）保留原切点。
    """
    if min_size <= 0 or split_after >= window_end:
        return split_after

    def _chunk_len(end: int) -> int:
        """与 _make_chunk 同口径：段落文本 + 段间 "\\n\\n"。"""
        return (
            units[end].global_end
            - units[start].global_start
            + 2 * (end - start)
        )

    if _chunk_len(split_after) >= min_size:
        return split_after

    cursor = split_after
    chapter_index = units[start].chapter_index
    while cursor + 1 <= window_end:
        nxt = units[cursor + 1]
        if nxt.chapter_index != chapter_index:
            break  # 章节边界不可跨越
        if nxt.global_start in scene_offsets:
            break  # 高置信度场景边界不可跨越
        if _chunk_len(cursor + 1) > max_size:
            break  # max 是硬上限
        cursor += 1
        if _chunk_len(cursor) >= min_size:
            break
    return cursor


def _make_chunk(
    units: list[ParagraphUnit],
    book_id: str,
    sequence: int,
    scene_order: list[int],
) -> AnalysisChunk:
    text = "\n\n".join(u.text for u in units)
    source_spans: list[tuple[int, int, int]] = []
    local_start = 0
    for unit in units:
        source_spans.append((unit.global_start, unit.global_end, local_start))
        local_start += len(unit.text) + 2
    start = units[0].global_start
    end = units[-1].global_end
    # chunk 属于覆盖其区间的场景：起始段所在场景 + 区间内新开启的场景
    covering = -1
    for s_idx, s_offset in enumerate(scene_order):
        if s_offset <= start:
            covering = s_idx
    scene_ids: list[int] = []
    if covering >= 0:
        scene_ids.append(covering)
    for s_idx, s_offset in enumerate(scene_order):
        if start < s_offset < end and s_idx not in scene_ids:
            scene_ids.append(s_idx)
    return AnalysisChunk(
        chunk_id=f"{book_id}:c{sequence}",
        book_id=book_id,
        chapter_id=units[0].chapter_index,
        chapter_index=units[0].chapter_index,
        sequence=sequence,
        text=text,
        global_start=start,
        global_end=end,
        scene_ids=scene_ids,
        source_spans=source_spans,
    )
