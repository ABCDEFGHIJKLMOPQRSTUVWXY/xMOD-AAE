# -*- coding: utf-8 -*-
"""reader_service 章节视图：不变量 + 黄金快照 +（PyQt 可导入时）GUI 对照。

覆盖计划 §4 契约要点：
- 段偏移单调、段内相对、不越界、铺满段落（拼接 == 展示文本）；
- chunk 段归属正确、文本 == 段内区间切片、音色按 speaker 归属；
- 未归属/未分析段 speaker 为 null；
- 黄金 JSON 快照对拍（chapter_0/1/99）；
- GUI ``MainWindow._build_display_from_segments`` 输出一致性（importorskip）。
"""
import json
import os

import pytest

from tests.fixtures.reader_setup import (
    BOOK_ID,
    GOLDEN_CHAPTER_INDEXES,
    seed_analyzed_store,
)

_GOLDEN_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "fixtures", "golden", "chapter_views.json",
)


@pytest.fixture(scope="module")
def reader_ctx(tmp_path_factory):
    """模块级共享：确定性种子库 + ReaderService（close 后自动清理）。"""
    from src.server.deps import init_deps, reset_deps
    from src.server.reader_service import ReaderService

    tmpdir = tmp_path_factory.mktemp("reader")
    ctx = seed_analyzed_store(os.path.join(str(tmpdir), "store.db"), str(tmpdir))
    reset_deps()
    deps = init_deps(store=ctx["store"], cache_dir=str(tmpdir))
    try:
        ctx["service"] = ReaderService(deps)
        yield ctx
    finally:
        ctx["repo"].close()
        reset_deps()


def _load_golden():
    with open(_GOLDEN_PATH, encoding="utf-8") as f:
        return json.load(f)


def _chunk_text_for(view):
    """每段 chunk 文本拼接 + 顺序校验的便捷映射。"""
    paras = view["paragraphs"]
    text_by_index = {p["paraIndex"]: p["text"] for p in paras}
    out = []
    for c in view["chunks"]:
        ptext = text_by_index[c["paraIndex"]]
        assert c["text"] == ptext[c["start"]:c["end"]], (
            f"chunk 文本 != 段内切片 p{c['paraIndex']} "
            f"[{c['start']}:{c['end']}]"
        )
        out.append(c)
    return out


# ── 不变量：段落 / 分段 ──────────────────────────────────────────
def test_paragraph_segment_invariants(reader_ctx):
    svc = reader_ctx["service"]
    for ch_index in range(reader_ctx["service"].open_book(BOOK_ID).total_chapters):
        view = svc.build_chapter_view(BOOK_ID, ch_index)
        assert view["totalChapters"] == 100
        assert view["chapterIndex"] == ch_index
        assert 0 <= len(view["paragraphs"])
        for para in view["paragraphs"]:
            text = para["text"]
            segs = para["segments"]
            assert segs, "每段至少一个分段"
            assert segs[0]["start"] == 0
            assert segs[-1]["end"] == len(text)
            for prev, cur in zip(segs, segs[1:]):
                assert prev["end"] == cur["start"], "分段必须铺满且无空隙"
                assert cur["start"] < cur["end"]
            assert all(0 <= s["start"] < s["end"] <= len(text) for s in segs)
            for s in segs:
                assert s["kind"] in ("dialogue", "narration")
                if s["kind"] == "narration":
                    assert s["speaker"] is None and s["speakerId"] is None


def test_paragraph_text_is_extract_concatenation(reader_ctx):
    """display/DB 对齐根基：段落原文 == 分段文本顺序拼接（extract 校验保证）。"""
    from services.analysis_service import parse_book_text
    from text_processor.dialogue import extract_spans

    svc = reader_ctx["service"]
    data = svc.open_book(BOOK_ID)
    for chapter in data.chapters:
        for para in chapter["paragraphs"]:
            assert "".join(s.text for s in extract_spans(para["text"])) == para["text"]


# ── 不变量：chunks ───────────────────────────────────────────────
def test_reader_view_to_session_chunk_keeps_driver(reader_ctx):
    """跨层契约：章节视图的 driver 必须原样到达播放会话。

    链路 reader_service._build_chunks → chunks_from_view → 预载核心
    `getattr(chunk, "driver_id", "")`。任一段字段名漂移都会让 MiMo 音色
    被送进 edge-tts 合成（曾实际发生），这里逐块核对。
    """
    from src.server.playback import chunks_from_view

    svc = reader_ctx["service"]
    view = svc.build_chapter_view(BOOK_ID, 0)
    session_chunks = chunks_from_view(view)
    assert len(session_chunks) == len(view["chunks"])
    assert session_chunks, "章节视图应产出 chunk"

    for view_chunk, session_chunk in zip(view["chunks"], session_chunks):
        assert session_chunk.driver_id == view_chunk["driver"], (
            f"chunk {view_chunk['index']} 驱动在转换中丢失："
            f"视图 {view_chunk['driver']!r} → 会话 {session_chunk.driver_id!r}"
        )
        assert session_chunk.voice_id == view_chunk["voiceId"]
    assert {c.driver_id for c in session_chunks} <= {"edge-tts", "mimo"}


def test_dialogue_without_character_voice_uses_full_narrator_settings(reader_ctx):
    from text_processor.dialogue import DialogueSegment

    svc = reader_ctx["service"]
    prompt = {"voice_description": "平稳清晰的女声"}
    chunks = svc._build_chunks(
        [[DialogueSegment(text="你好。", is_dialogue=True, speaker="尚未配音的角色")]],
        {"_narrator_": "冰糖"},
        {"_narrator_": {"driver": "mimo", "voice_params": prompt}},
    )
    assert len(chunks) == 1
    assert chunks[0]["driver"] == "mimo"
    assert chunks[0]["voiceId"] == "冰糖"
    assert chunks[0]["voiceParams"] == prompt


def test_chunk_invariants(reader_ctx):
    svc = reader_ctx["service"]
    data = svc.open_book(BOOK_ID)
    for ch_index, _ch in enumerate(data.chapters):
        view = svc.build_chapter_view(BOOK_ID, ch_index)
        chunks = _chunk_text_for(view)  # 校验 chunk.text == 段内切片
        assert chunks
        # chunk 序号连续、段内区间互不重叠并按序铺满整段
        for i, c in enumerate(chunks):
            assert c["index"] == i
        by_para: dict[int, list] = {}
        for c in chunks:
            by_para.setdefault(c["paraIndex"], []).append(c)
        for para in view["paragraphs"]:
            plist = by_para[para["paraIndex"]]
            assert plist[0]["start"] == 0
            assert plist[-1]["end"] == len(para["text"])
            for a, b in zip(plist, plist[1:]):
                assert a["end"] == b["start"]
        # 每个 chunk 都有音色归属（voice + driver）
        for c in chunks:
            assert c["voiceId"]
            assert c["driver"] in ("edge-tts", "mimo")


def test_chunk_voice_follows_dialogue_speaker(reader_ctx):
    """对白 chunk 用角色音色；旁白/引号片段回落旁白音色。"""
    from tests.fixtures.reader_setup import FIXED_VOICES

    svc = reader_ctx["service"]
    view = svc.build_chapter_view(BOOK_ID, 0)
    paras = view["paragraphs"]
    by_index = {p["paraIndex"]: p for p in paras}
    narrator = "zh-CN-XiaoxiaoNeural"
    for c in view["chunks"]:
        para = by_index[c["paraIndex"]]
        match = next(
            (
                s
                for s in para["segments"]
                if s["kind"] == "dialogue"
                and s["start"] == c["start"]
                and s["end"] == c["end"]
            ),
            None,
        )
        if match is not None and match["speaker"]:
            # 对白 chunk：取该角色固定音色
            expected = FIXED_VOICES[match["speaker"]][0]
            assert c["voiceId"] == expected, (
                f"chunk {c['index']} 应用 {match['speaker']} 音色，"
                f"实际 {c['voiceId']}"
            )
        else:
            # 无对白段的旁白 chunk（含段落间整段旁白）
            assert c["voiceId"] == narrator


def test_unattributed_filler_chapter_has_null_speakers(reader_ctx):
    """无归属填充章（未跑分析）：speaker 全 null、音色全旁白。"""
    svc = reader_ctx["service"]
    view = svc.build_chapter_view(BOOK_ID, 5)
    for para in view["paragraphs"]:
        for s in para["segments"]:
            if s["kind"] == "dialogue":
                assert s["speaker"] is None and s["speakerId"] is None
    assert all(c["voiceId"] == "zh-CN-XiaoxiaoNeural" for c in view["chunks"])


# ── 黄金快照对拍 ─────────────────────────────────────────────────
def test_golden_snapshot(reader_ctx):
    svc = reader_ctx["service"]
    golden = _load_golden()
    for ch_index in GOLDEN_CHAPTER_INDEXES:
        key = f"chapter_{ch_index}"
        assert svc.build_chapter_view(BOOK_ID, ch_index) == golden[key], (
            f"{key} 与黄金对拍不一致——若有意改动契约，请运行 "
            "python scripts/capture_reader_golden.py 重新生成并复审 diff。"
        )


# ── GUI 对照（PyQt 可导入时开启）────────────────────────────────
def test_gui_display_segments_consistency(reader_ctx):
    """展示文本与全局偏移与 Qt ReaderView 接收的数据一致。

    对照 GUI ``_build_display_from_segments``（static）在本库 parse 数据上
    的输出：全局展示文本 == 逐段展示文本的 \\n 拼接；全局偏移减去段落
    累计游标后与本章 JSON 段偏移逐一相等。
    """
    MainWindow = pytest.importorskip("ui.main_window").MainWindow
    from text_processor.dialogue import DialogueSegment

    svc = reader_ctx["service"]
    data = svc.open_book(BOOK_ID)
    for ch_index in GOLDEN_CHAPTER_INDEXES:
        chapter = data.chapters[ch_index]
        view = svc.build_chapter_view(BOOK_ID, ch_index)

        para_segments: list[list[DialogueSegment]] = []
        for para in chapter["paragraphs"]:
            para_segments.append(
                [
                    DialogueSegment(
                        text=s["text"],
                        start=s["start"],
                        end=s["end"],
                        is_dialogue=bool(s["is_dialogue"]),
                    )
                    for s in para["segments"]
                ]
            )
        display_text, global_segments = MainWindow._build_display_from_segments(
            para_segments
        )
        expected_display = "\n".join(p["text"] for p in view["paragraphs"])
        assert display_text == expected_display

        # 全局段偏移逐段对齐（对话/旁白均含）：global = 段落累计游标 + 段内偏移
        giter = iter(global_segments)
        cursor = 0
        for view_para in view["paragraphs"]:
            base = cursor
            for view_seg in view_para["segments"]:
                gstart, gend, _isd = next(giter)
                assert (base + view_seg["start"], base + view_seg["end"]) == (
                    gstart,
                    gend,
                )
            cursor = base + len(view_para["text"]) + 1  # 段间 \n
        assert next(giter, None) is None


def test_gui_parity_speaker_gt_match(reader_ctx):
    """归属展示与 GT 一致（chapter_0 全部 GT 对白能按名字找到 speaker）。"""
    from tests.fixtures.test_novel_a import CHARACTERS, GROUND_TRUTH

    svc = reader_ctx["service"]
    view = svc.build_chapter_view(BOOK_ID, 0)
    got = {}
    for para in view["paragraphs"]:
        for s in para["segments"]:
            if s["kind"] == "dialogue" and s["speaker"]:
                got.setdefault(s["speaker"], 0)
                got[s["speaker"]] += 1
    assert "张三" in got and "李四" in got and "铁柱" in got
    # 第一章 GT 覆盖的名字都在展示里出现
    ch0_names = {
        CHARACTERS[g.character_id]
        for g in GROUND_TRUTH
        if g.chapter == "第一章 归乡"
    }
    assert ch0_names.issubset(set(got))
