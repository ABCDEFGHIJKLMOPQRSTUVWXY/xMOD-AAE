# -*- coding: utf-8 -*-
"""规范文本与可重建坐标（P2-01）。

旧解析器（services.analysis_service.parse_book_text）在段级做了三件不可逆的
事：丢弃不足 5 字的短段、对每段 strip() 吃掉精确边界、用「各章 content 以
换行拼接」得到并非原文的偏移空间。本模块给出另一套纯函数：

- 文档文本（Document.text）是唯一坐标基准，偏移一律是 Python 码点；
- 段落/分段区间都能 slice 回原文，段间空白逐字记录在 lead/separator/tail；
- 分段对段落是精确铺满（无空隙、无重叠），拼起来等于段落原文。

模块不读文件、不写库、不看设置。新解析器进入正式修订由 P2-02 负责；在那之前
旧 parse_book_text 的语义保持冻结（见 docs/contracts/REFACTOR_CONTRACTS.md §0）。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from typing import Iterator

from text_processor.chapter import HEADING_PATTERNS
from text_processor.dialogue import extract_spans

#: 新解析器修订标记。P2-02 用它和原文/规范文本指纹共同决定复用还是新建修订。
PARSER_VERSION = "canonical-v1"

#: 段与段之间的分隔：一个换行、若干空白、再一个换行（\s 含 \u3000）。
#: 贪心匹配把连续空行整段吃掉，所以分隔符本身可以原样还原。
BOUNDARY_RE = re.compile(r"\n\s*\n")

#: 序言（首个章节标题之前的内容）在章节序号里的占位标题。
PREFACE_TITLE = "序言"

#: 整篇没有可识别标题时的单章标题（与旧实现一致）。
WHOLE_TEXT_TITLE = "全文"

PRELUDE_KIND = "preface"
CHAPTER_KIND = "chapter"

DIALOGUE = "dialogue"
NARRATION = "narration"

#: 规范解析器对分段的判定：引号内 1 字就算对白（旧实现要 3 字，短对白会被
#: 判成旁白）；分段长度下限仍是 2——冒号与引号重叠解析会留下 1 字符的「开引号」
#: 伪分段，放宽到 1 会把它当成独立对白，污染归属与音色。
MIN_QUOTE_LEN = 1
MIN_SPAN_LEN = 2


@dataclass(frozen=True)
class TextSpan:
    """绝对码点区间 [start, end)，基准是 Document.text。"""

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 0 or self.end < self.start:
            raise ValueError(f"非法区间: [{self.start}, {self.end})")

    def __len__(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Segment:
    """段内分段：对话或旁白。区间相对所在段落的起点（与 DB start_offset 同义）。"""

    span: TextSpan
    kind: str
    speaker: str | None = None

    @property
    def is_dialogue(self) -> bool:
        return self.kind == DIALOGUE


@dataclass(frozen=True)
class Paragraph:
    """段落。span 是去掉首尾空白后的精确区间，separator 是紧随其后的字面空白。"""

    para_index: int
    span: TextSpan
    segments: tuple[Segment, ...]
    separator: str = ""

    def text(self, document: "Document") -> str:
        return document.text_of(self.span)


@dataclass(frozen=True)
class Section:
    """章节或序言。区间 span 铺满全文，章节之间没有缝隙。"""

    section_index: int
    kind: str
    title: str
    span: TextSpan
    paragraphs: tuple[Paragraph, ...]
    lead: str = ""
    tail: str = ""

    @property
    def is_preface(self) -> bool:
        return self.kind == PRELUDE_KIND


@dataclass(frozen=True)
class Document:
    text: str
    sections: tuple[Section, ...]
    parser_version: str = PARSER_VERSION

    # ── 查询 ────────────────────────────────────────────────────────
    def text_of(self, span: TextSpan) -> str:
        return self.text[span.start : span.end]

    def section(self, section_index: int) -> Section:
        for item in self.sections:
            if item.section_index == section_index:
                return item
        raise KeyError(f"没有章节: {section_index}")

    def iter_paragraphs(self) -> Iterator[tuple[Section, Paragraph]]:
        for section in self.sections:
            for paragraph in section.paragraphs:
                yield section, paragraph

    def iter_segments(self) -> Iterator[tuple[Section, Paragraph, Segment]]:
        for section, paragraph in self.iter_paragraphs():
            for segment in paragraph.segments:
                yield section, paragraph, segment

    def segment_span(self, paragraph: Paragraph, segment: Segment) -> TextSpan:
        """分段的绝对区间（Segment.span 相对段落起点）。"""
        return TextSpan(
            paragraph.span.start + segment.span.start,
            paragraph.span.start + segment.span.end,
        )

    # ── 度量 ────────────────────────────────────────────────────────
    @property
    def char_count(self) -> int:
        """码点数（len(str)），不是 UTF-16 长度。"""
        return len(self.text)

    @property
    def parse_shape(self) -> list[dict]:
        """与旧 parse_book_text 同形的结构，供 P2-02 写入新修订。

        与旧实现的差别只有两处，且都是本任务要修的：短段不再丢、区间与原文
        逐字一致（因此 content 不再 strip()）。
        """
        chapters: list[dict] = []
        for section in self.sections:
            chapters.append(
                {
                    "title": section.title,
                    "content": self.text_of(section.span),
                    "kind": section.kind,
                    "section_index": section.section_index,
                    "start": section.span.start,
                    "end": section.span.end,
                    "lead": section.lead,
                    "tail": section.tail,
                    "paragraphs": [
                        {
                            "text": self.text_of(paragraph.span),
                            "start": paragraph.span.start,
                            "end": paragraph.span.end,
                            "separator": paragraph.separator,
                            "segments": [
                                {
                                    "text": self.text_of(self.segment_span(paragraph, segment)),
                                    "start": segment.span.start,
                                    "end": segment.span.end,
                                    "is_dialogue": segment.is_dialogue,
                                    "speaker": segment.speaker,
                                }
                                for segment in paragraph.segments
                            ],
                        }
                        for paragraph in section.paragraphs
                    ],
                }
            )
        return chapters

    def fingerprint(self) -> str:
        """规范文本指纹。同内容不同换行风格得到同一个值（P2-02 复用修订）。"""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


# ── 入口 ────────────────────────────────────────────────────────────


def normalize(raw: str) -> str:
    """去掉 BOM，\\r\\n / \\r → \\n；不 trim、不做其它改写。"""
    if raw.startswith("\ufeff"):
        raw = raw[1:]
    return raw.replace("\r\n", "\n").replace("\r", "\n")


def parse(raw: str) -> Document:
    """原文 → Document。幂等：parse(normalize(x)) 与 parse(x) 同结果。"""
    text = normalize(raw)
    headings = _heading_matches(text)
    sections: list[Section] = []

    if not headings:
        if text.strip():
            sections.append(
                _build_section(text, 0, CHAPTER_KIND, WHOLE_TEXT_TITLE, 0, len(text))
            )
        return Document(text=text, sections=tuple(sections), parser_version=PARSER_VERSION)

    first_heading = headings[0][0]
    if text[:first_heading].strip():
        sections.append(
            _build_section(text, 0, PRELUDE_KIND, PREFACE_TITLE, 0, first_heading)
        )

    for position, (start, end_of_heading) in enumerate(headings):
        section_index = len(sections)
        end = headings[position + 1][0] if position + 1 < len(headings) else len(text)
        title = text[start:end_of_heading].strip()
        sections.append(_build_section(text, section_index, CHAPTER_KIND, title, start, end))

    return Document(text=text, sections=tuple(sections), parser_version=PARSER_VERSION)


def _heading_matches(text: str) -> list[tuple[int, int]]:
    """按既有章节标题样式找标题行，返回 (行首, 行尾)；只认第一种命中样式。"""
    for pattern in HEADING_PATTERNS:
        matches = [(match.start(), match.end()) for match in pattern.finditer(text)]
        if matches:
            return matches
    return []


def _build_section(
    text: str,
    section_index: int,
    kind: str,
    title: str,
    start: int,
    end: int,
) -> Section:
    section_body = text[start:end]
    cores = _paragraph_cores(section_body)
    if not cores:
        return Section(
            section_index=section_index,
            kind=kind,
            title=title,
            span=TextSpan(start, end),
            paragraphs=(),
            lead=section_body,
        )

    paragraphs: list[Paragraph] = []
    for index, (core_start, core_end) in enumerate(cores):
        next_start = cores[index + 1][0] if index + 1 < len(cores) else len(section_body)
        paragraphs.append(
            Paragraph(
                para_index=index,
                span=TextSpan(start + core_start, start + core_end),
                segments=_partition(section_body[core_start:core_end]),
                separator=section_body[core_end:next_start],
            )
        )

    tail = paragraphs[-1].separator
    if tail:
        paragraphs[-1] = replace(paragraphs[-1], separator="")
    return Section(
        section_index=section_index,
        kind=kind,
        title=title,
        span=TextSpan(start, end),
        paragraphs=tuple(paragraphs),
        lead=section_body[: cores[0][0]],
        tail=tail,
    )


def _paragraph_cores(section_body: str) -> list[tuple[int, int]]:
    """段落「核」区间：按空行切开后去掉首尾空白；纯空白块不是段落。"""
    cores: list[tuple[int, int]] = []
    cursor = 0
    boundaries = [match.start() for match in BOUNDARY_RE.finditer(section_body)]
    boundaries.append(len(section_body))
    for boundary_start in boundaries:
        core = _trimmed(section_body, cursor, boundary_start)
        if core is not None:
            cores.append(core)
        match = BOUNDARY_RE.match(section_body, boundary_start)
        cursor = match.end() if match else len(section_body)
    return cores


def _trimmed(source: str, start: int, end: int) -> tuple[int, int] | None:
    chunk = source[start:end]
    stripped = chunk.strip()
    if not stripped:
        return None
    lead = len(chunk) - len(chunk.lstrip())
    return start + lead, start + lead + len(stripped)


def _partition(paragraph_text: str) -> tuple[Segment, ...]:
    """把 extract_spans 的结果整理成对段落的精确铺满。

    旧实现在重叠/回退时把整段当旁白，会丢掉内部的对话切分。这里保留它的判定，
    但负责补齐空隙、裁掉越界与重叠，因此「拼接 == 段落原文」恒成立。
    """
    length = len(paragraph_text)
    if length == 0:
        return ()
    spans: list[tuple[int, int, str, str | None]] = []
    for segment in extract_spans(
        paragraph_text, min_quote_len=MIN_QUOTE_LEN, min_span_len=MIN_SPAN_LEN
    ):
        kind = DIALOGUE if segment.is_dialogue else NARRATION
        spans.append((segment.start, segment.end, kind, segment.speaker))
    spans.sort(key=lambda item: (item[0], item[1]))

    result: list[Segment] = []
    cursor = 0
    for start, end, kind, speaker in spans:
        start = max(0, min(start, length))
        end = max(start, min(end, length))
        if start < cursor:
            start = cursor
        if end <= start:
            continue
        if start > cursor:
            result.append(Segment(span=TextSpan(cursor, start), kind=NARRATION))
        result.append(Segment(span=TextSpan(start, end), kind=kind, speaker=speaker))
        cursor = end
    if cursor < length:
        result.append(Segment(span=TextSpan(cursor, length), kind=NARRATION))
    return tuple(result)
