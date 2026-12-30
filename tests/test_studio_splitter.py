# -*- coding: utf-8 -*-
"""Studio 确定性切句（S-03）：对白/旁白、标点、坐标、超长句与重切计划。"""
from __future__ import annotations

import pytest

from studio.splitter import (
    MAX_LINE_CHARS,
    MAX_TEXT_CHARS,
    plan_split,
    split_text,
)


def test_split_empty_and_whitespace():
    assert split_text("") == []
    assert split_text("  \n\n\t ") == []


def test_split_paragraphs_narration_and_quoted_dialogue():
    text = "她推门进来。\n\n“你好。”\n\n他点点头，走了。"
    drafts = split_text(text)
    assert [(d["kind"], d["text"]) for d in drafts] == [
        ("narration", "她推门进来。"),
        ("dialogue", "你好。"),
        ("narration", "他点点头，走了。"),
    ]
    assert [d["para"] for d in drafts] == [0, 2, 4]
    # 坐标可回写原文
    for draft in drafts:
        assert text[draft["start"] : draft["end"]] == draft["text"]


def test_quote_delimiters_do_not_become_standalone_lines():
    drafts = split_text("他说：“你来了。”然后笑了。")
    texts = [d["text"] for d in drafts]
    assert "“" not in texts and "”" not in texts
    assert all(d["text"].strip() for d in drafts)
    assert any(d["text"] == "你来了。" for d in drafts)


def test_sentence_splitting_keeps_terminator_runs_and_closers():
    drafts = split_text("等等……真的吗？！好。")
    assert [d["text"] for d in drafts] == ["等等……", "真的吗？！", "好。"]


def test_colon_speaker_cue_kept_as_narration():
    drafts = split_text("张三：走吧！我们出发。")
    assert [(d["kind"], d["text"]) for d in drafts] == [
        ("narration", "张三："),
        ("dialogue", "走吧！"),
        ("dialogue", "我们出发。"),
    ]


def test_long_sentence_prefers_soft_break_and_caps_each_line():
    text = "".join("啊" for _ in range(120)) + "，" + "".join("呀" for _ in range(250))
    drafts = split_text(text)
    assert len(drafts) >= 3
    assert all(len(d["text"]) <= MAX_LINE_CHARS for d in drafts)
    assert drafts[0]["text"].endswith("，")
    assert "".join(d["text"] for d in drafts) == text


def test_long_sentence_hard_cut_without_punctuation():
    text = "字" * 450
    drafts = split_text(text)
    assert [len(d["text"]) for d in drafts] == [200, 200, 50]
    assert "".join(d["text"] for d in drafts) == text


def test_text_over_limit_rejected():
    with pytest.raises(ValueError):
        split_text("字" * (MAX_TEXT_CHARS + 1))


def test_crlf_normalized_and_offsets_follow_normalized_text():
    drafts = split_text("第一句。\r\n\r\n第二句。")
    assert [d["text"] for d in drafts] == ["第一句。", "第二句。"]
    normalized = "第一句。\n\n第二句。"
    for draft in drafts:
        assert normalized[draft["start"] : draft["end"]] == draft["text"]


def test_plan_split_reuses_same_text_and_preserves_leftover_locked():
    drafts = [
        {"kind": "narration", "text": "新开头。", "para": 0, "start": 0, "end": 4},
        {"kind": "narration", "text": "保留句。", "para": 0, "start": 4, "end": 8},
    ]
    existing = [
        {"id": "old-1", "text": "旧句。", "locked": 0},
        {"id": "old-2", "text": "保留句。", "locked": 0},
        {"id": "old-3", "text": "锁定旧句。", "locked": 1},
        {"id": "old-4", "text": "删除句。", "locked": 0},
    ]
    ordered, leftover_locked, delete_ids = plan_split(drafts, existing)
    assert [entry["existing_id"] for entry in ordered] == [None, "old-2"]
    assert leftover_locked == ["old-3"]
    assert delete_ids == ["old-1", "old-4"]


def test_plan_split_reuses_each_match_once():
    drafts = [
        {"kind": "narration", "text": "重复。", "para": 0, "start": 0, "end": 3},
        {"kind": "narration", "text": "重复。", "para": 0, "start": 3, "end": 6},
    ]
    existing = [
        {"id": "a", "text": "重复。", "locked": 0},
        {"id": "b", "text": "重复。", "locked": 0},
    ]
    ordered, leftover_locked, delete_ids = plan_split(drafts, existing)
    assert [entry["existing_id"] for entry in ordered] == ["a", "b"]
    assert leftover_locked == [] and delete_ids == []
