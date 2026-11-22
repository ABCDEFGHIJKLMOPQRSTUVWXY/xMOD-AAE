# -*- coding: utf-8 -*-
"""三类标识与码点/UTF-16 换算（P2-01）。

重构方案要求「拆开原文 segment、analysis chunk、audio chunk 概念」。三者现在
共用 chunk 一词但语义完全不同：

===============  =================  =====================================
概念             作用域              是否文本坐标
===============  =================  =====================================
SegmentRef       书 → 修订 → 章节/段  是：段落的分区，与切块计划无关
AnalysisChunkRef 书 → 修订 → 计划 → 块 是：计划内的正文区间
AudioChunkRef    缓存键（驱动+音色+参数+文本+速度）  否：只有合成产物身份
===============  =================  =====================================

后端一切偏移是 **Python 码点**；浏览器 DOM 只认 UTF-16 下标。换算只在这里
（Python 侧自检）和 web/src/reader/model.ts（前端唯一落点）各实现一次，
两侧用同一份 docs/contracts/fixtures/coordinates.v1.json 对拍。
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

#: 旧契约里的 segment_id 形状（analysis_pipeline/models.py）：仅在同一修订内唯一。
SEGMENT_ID_RE = re.compile(r"^ch(?P<chapter>-?\d+):p(?P<para>-?\d+):s(?P<span>-?\d+)$")

#: 音频缓存键：md5 十六进制（tts_engine/cache_manager.py 生成）。
AUDIO_CACHE_KEY_RE = re.compile(r"^[0-9a-f]{32}$")


# ── 码点 ↔ UTF-16 ───────────────────────────────────────────────────


def code_point_to_utf16(text: str, code_point: int) -> int:
    """码点下标 → UTF-16 下标（BMP 外字符占 2 个 UTF-16 单元）。"""
    return _check_index(text, code_point, _utf16_offsets(text), "码点")


def utf16_to_code_point(text: str, utf16_index: int) -> int:
    """UTF-16 下标 → 码点下标。

    落在代理对中间时返回该字符的码点下标（向下取整）：DOM 的 Range 端点
    不会落在代理对内部，真出现时按「整个字符」处理，不产生半个字符的区间。
    """
    offsets = _utf16_offsets(text)
    if utf16_index < 0 or utf16_index > offsets[-1]:
        raise ValueError(f"UTF-16 下标越界: {utf16_index}（长度 {offsets[-1]}）")
    return max(0, bisect_right(offsets, utf16_index) - 1)


def utf16_length(text: str) -> int:
    return _utf16_offsets(text)[-1]


def _utf16_offsets(text: str) -> list[int]:
    """每个码点对应的 UTF-16 起点，末尾追加总长度（长度 = 码点数 + 1）。"""
    offsets: list[int] = []
    cursor = 0
    for char in text:
        offsets.append(cursor)
        cursor += 2 if ord(char) > 0xFFFF else 1
    offsets.append(cursor)
    return offsets


def _check_index(text: str, index: int, offsets: list[int], label: str) -> int:
    if index < 0 or index > len(text):
        raise ValueError(f"{label}下标越界: {index}（长度 {len(text)}）")
    return offsets[index]


@dataclass(frozen=True)
class CodePointIndex:
    """一份文本的码点↔UTF-16 映射表（只读，可复用于整章）。"""

    text: str

    @property
    def offsets(self) -> list[int]:
        return _utf16_offsets(self.text)

    def to_utf16(self, code_point: int) -> int:
        return code_point_to_utf16(self.text, code_point)

    def to_code_point(self, utf16_index: int) -> int:
        return utf16_to_code_point(self.text, utf16_index)


# ── 标识 ────────────────────────────────────────────────────────────


def segment_id(chapter_index: int, para_index: int, span_index: int) -> str:
    """段落分区标识。span_index 为段内对白序号，旁白恒为 -1（沿用旧契约）。"""
    return f"ch{chapter_index}:p{para_index}:s{span_index}"


def parse_segment_id(value: str) -> tuple[int, int, int]:
    match = SEGMENT_ID_RE.match(value)
    if not match:
        raise ValueError(f"不是 segment_id: {value!r}")
    return int(match["chapter"]), int(match["para"]), int(match["span"])


@dataclass(frozen=True)
class SegmentRef:
    """原文分区。只有带上 revision_id 才是全局唯一的文本坐标。"""

    revision_id: str
    chapter_index: int
    para_index: int
    span_index: int

    @property
    def segment_id(self) -> str:
        return segment_id(self.chapter_index, self.para_index, self.span_index)

    @property
    def scoped_id(self) -> str:
        return f"{self.revision_id}/{self.segment_id}"


@dataclass(frozen=True)
class AnalysisChunkRef:
    """一次切块计划里的分析块。chunk_id 形如 {book_id}:c{sequence}。"""

    book_id: str
    revision_id: str
    chunk_plan_id: str
    chunk_id: str

    @property
    def scoped_id(self) -> str:
        return f"{self.revision_id}/{self.chunk_plan_id}/{self.chunk_id}"


@dataclass(frozen=True)
class AudioChunkRef:
    """合成产物身份（缓存键）。不是文本坐标：同一段文本换音色即换键。"""

    cache_key: str

    def __post_init__(self) -> None:
        if not AUDIO_CACHE_KEY_RE.match(self.cache_key):
            raise ValueError(f"不是音频缓存键: {self.cache_key!r}")
