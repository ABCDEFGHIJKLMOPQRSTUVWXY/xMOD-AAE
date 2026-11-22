# -*- coding: utf-8 -*-
"""P2-01：规范文本、可重建范围与码点/UTF-16 坐标。

断言只针对本任务承诺的三件事：
1. 不丢内容（短段、序言、嵌套引号、BMP 外字符、混合换行）；
2. 任何区间都能 slice 回原文（段落 + 分隔符、段落 = 分段无缝铺满）；
3. 三种标识不混用，后端码点与浏览器 UTF-16 用同一份 fixture 对拍。
"""
from __future__ import annotations

import json
import os

import pytest

from tests.fixtures import corpus
from text_processor import canonical, coordinates

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COORDINATE_FIXTURE = os.path.join(
    REPO_ROOT, "docs", "contracts", "fixtures", "coordinates.v1.json"
)

SAMPLES = {
    "short_dialogue": corpus.SHORT_DIALOGUE,
    "short_lines": corpus.SHORT_LINES,
    "preface": corpus.PREFACE,
    "nested_quotes": corpus.NESTED_QUOTES,
    "extension_b": corpus.EXTENSION_B,
    "emoji_lines": corpus.EMOJI_LINES,
    "crlf_mixed": corpus.CRLF_MIXED,
    "gbk_safe": corpus.GBK_SAFE,
    "identity_reveal": corpus.IDENTITY_REVEAL,
}


def absolute(
    document: canonical.Document,
    paragraph: canonical.Paragraph,
    segment: canonical.Segment,
) -> str:
    return document.text_of(document.segment_span(paragraph, segment))


def test_short_paragraphs_and_dialogue_are_kept():
    document = canonical.parse(corpus.SHORT_LINES)
    texts = [paragraph.text(document) for _, paragraph in document.iter_paragraphs()]
    assert texts == ["第一章 短", "嗯。", "“嗯。”", "。"]
    # 旧解析器丢弃不足 5 字的段落；新解析器连 1 字都保留。
    assert "。" in texts


def test_preface_is_kept_before_first_chapter():
    document = canonical.parse(corpus.PREFACE)
    assert [section.section_index for section in document.sections] == [0, 1]
    preface = document.sections[0]
    assert preface.kind == "preface"
    assert preface.title == canonical.PREFACE_TITLE
    assert document.text_of(preface.span) == "《残卷》\n\n作者：某人\n\n"
    chapter = document.sections[1]
    assert chapter.kind == "chapter"
    assert chapter.title == "第一章 起"
    assert chapter.span.start == len("《残卷》\n\n作者：某人\n\n")


def test_headingless_text_is_one_chapter():
    document = canonical.parse("风起了。\n\n“走。”\n")
    assert len(document.sections) == 1
    section = document.sections[0]
    assert (section.kind, section.title) == ("chapter", canonical.WHOLE_TEXT_TITLE)
    assert document.text_of(section.span) == "风起了。\n\n“走。”\n"


def test_empty_text_has_no_sections():
    for raw in ("", "\n\n   \n", "\ufeff"):
        assert canonical.parse(raw).sections == ()


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_sections_tile_the_whole_document(name):
    document = canonical.parse(SAMPLES[name])
    assert "".join(document.text_of(section.span) for section in document.sections) == document.text
    cursor = 0
    for section in document.sections:
        assert section.span.start == cursor
        cursor = section.span.end
    assert cursor == len(document.text)


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_paragraphs_and_separators_rebuild_each_section(name):
    document = canonical.parse(SAMPLES[name])
    for section in document.sections:
        rebuilt = section.lead + "".join(
            paragraph.text(document) + paragraph.separator
            for paragraph in section.paragraphs
        ) + section.tail
        assert rebuilt == document.text_of(section.span)
        # 段落区间本身也必须是原文的精确切片，且已去掉首尾空白。
        for paragraph in section.paragraphs:
            raw = document.text_of(paragraph.span)
            assert raw == raw.strip() and raw != ""


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_segments_tile_each_paragraph_exactly(name):
    document = canonical.parse(SAMPLES[name])
    for _, paragraph in document.iter_paragraphs():
        if not paragraph.segments:
            assert document.text_of(paragraph.span) == ""
            continue
        assert paragraph.segments[0].span.start == 0
        assert paragraph.segments[-1].span.end == len(document.text_of(paragraph.span))
        for left, right in zip(paragraph.segments, paragraph.segments[1:]):
            assert left.span.end == right.span.start, "分段之间不能有空隙或重叠"
        joined = "".join(absolute(document, paragraph, seg) for seg in paragraph.segments)
        assert joined == document.text_of(paragraph.span)


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_line_endings_are_normalized_once(name):
    document = canonical.parse(SAMPLES[name])
    assert "\r" not in document.text
    again = canonical.parse(document.text)
    assert again.text == document.text
    assert again.fingerprint() == document.fingerprint()
    assert [section.span for section in again.sections] == [
        section.span for section in document.sections
    ]


def test_crlf_and_cr_share_one_fingerprint():
    lf = corpus.CRLF_MIXED.replace("\r\n", "\n").replace("\r", "\n")
    assert canonical.parse(corpus.CRLF_MIXED).fingerprint() == canonical.parse(lf).fingerprint()


def test_emoji_and_extension_b_keep_character_boundaries():
    for raw in (corpus.EMOJI_LINES, corpus.EXTENSION_B):
        document = canonical.parse(raw)
        assert coordinates.utf16_length(document.text) > len(document.text)
        for _, paragraph in document.iter_paragraphs():
            for segment in paragraph.segments:
                text = absolute(document, paragraph, segment)
                assert text == document.text_of(document.segment_span(paragraph, segment))
            for boundary in (paragraph.span.start, paragraph.span.end):
                utf16 = coordinates.code_point_to_utf16(document.text, boundary)
                assert coordinates.utf16_to_code_point(document.text, utf16) == boundary


def test_repeated_dialogue_gets_distinct_references():
    raw = "第一章 好\n\n“好。”\n\n“好。”\n\n“好。”\n"
    document = canonical.parse(raw)
    refs = []
    for section, paragraph in document.iter_paragraphs():
        dialogue_index = 0
        for segment in paragraph.segments:
            if segment.is_dialogue:
                ref = coordinates.SegmentRef(
                    revision_id="rev-1",
                    chapter_index=section.section_index,
                    para_index=paragraph.para_index,
                    span_index=dialogue_index,
                )
                refs.append(ref)
                dialogue_index += 1
    assert len(refs) == 3
    assert len({ref.segment_id for ref in refs}) == 3
    assert len({ref.scoped_id for ref in refs}) == 3
    assert [paragraph.para_index for paragraph in document.sections[0].paragraphs] == [0, 1, 2, 3]


def test_long_range_alias_sample_keeps_positions():
    """长距离称呼/身份揭示样本：别名与本名分属两章，位置不能被解析抹平。"""
    document = canonical.parse(corpus.LONG_RANGE_ALIAS)
    assert len(document.sections) == 2
    first, second = document.sections
    assert "阿沅" in document.text_of(first.span)
    assert "沈沅" not in document.text_of(first.span), "本名不能在第一章提前出现"
    assert "沈沅" in document.text_of(second.span)
    assert len(first.paragraphs) >= 30
    assert len(second.paragraphs) >= 30


def test_nested_quotes_are_not_lost():
    document = canonical.parse(corpus.NESTED_QUOTES)
    body = [
        paragraph.text(document)
        for _, paragraph in document.iter_paragraphs()
    ]
    assert "‘别等’" in body[1]
    dialogue = [
        absolute(document, paragraph, seg)
        for _, paragraph in document.iter_paragraphs()
        for seg in paragraph.segments
        if seg.is_dialogue
    ]
    assert any("‘别等’" in text for text in dialogue)
    assert any("没接话" in text for text in body)


def test_parse_shape_matches_legacy_writer_contract():
    chapters = canonical.parse(corpus.PREFACE).parse_shape
    assert {"title", "content", "paragraphs"} <= set(chapters[0])
    assert chapters[0]["content"] == "《残卷》\n\n作者：某人\n\n"
    for chapter in chapters:
        for paragraph in chapter["paragraphs"]:
            assert set(paragraph) >= {"text", "segments", "start", "end"}
            for segment in paragraph["segments"]:
                assert set(segment) == {"text", "start", "end", "is_dialogue", "speaker"}


def _load_coordinate_cases() -> list[dict]:
    with open(COORDINATE_FIXTURE, encoding="utf-8") as handle:
        return json.load(handle)["cases"]


@pytest.mark.parametrize("case", _load_coordinate_cases(), ids=lambda case: case["id"])
def test_shared_coordinate_fixture(case):
    """同一份 fixture 也给 web/src/reader/model.test.ts 用：两侧必须一致。"""
    text = case["text"]
    assert len(text) == len(case["codePointOffsets"]) - 1
    if "rawText" in case:
        assert canonical.parse(case["rawText"]).text == text
    for code_point, utf16 in zip(case["codePointOffsets"], case["utf16Offsets"]):
        assert coordinates.code_point_to_utf16(text, code_point) == utf16
        assert coordinates.utf16_to_code_point(text, utf16) == code_point
    assert coordinates.utf16_length(text) == case["utf16Offsets"][-1]


def test_coordinate_helpers_reject_out_of_range():
    with pytest.raises(ValueError):
        coordinates.code_point_to_utf16("ab", 3)
    with pytest.raises(ValueError):
        coordinates.utf16_to_code_point("ab", 3)
    with pytest.raises(ValueError):
        coordinates.utf16_to_code_point("ab", -1)


def test_three_identifier_namespaces_do_not_collide():
    ref = coordinates.SegmentRef("legacy:book:abc", 0, 2, 1)
    assert ref.segment_id == "ch0:p2:s1"
    assert ref.scoped_id == "legacy:book:abc/ch0:p2:s1"
    assert coordinates.parse_segment_id(ref.segment_id) == (0, 2, 1)

    chunk = coordinates.AnalysisChunkRef("book-1", "rev-1", "plan-1", "book-1:c0")
    assert chunk.scoped_id == "rev-1/plan-1/book-1:c0"

    audio = coordinates.AudioChunkRef("d41d8cd98f00b204e9800998ecf8427e")
    assert audio.cache_key.startswith("d41d8")

    with pytest.raises(ValueError):
        coordinates.parse_segment_id("book-1:c0")
    with pytest.raises(ValueError):
        coordinates.AudioChunkRef("ch0:p2:s1")
