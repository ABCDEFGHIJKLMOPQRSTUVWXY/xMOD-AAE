# -*- coding: utf-8 -*-
"""P3-04：角色 / 人工纠错 / 音色分配服务。

覆盖完成条件：

- 重分析与改名不改人工音色 → ``test_auto_assign_only_fills_empty``、
  ``test_rename_preserves_voice``；
- 指定已有/新角色和清除覆盖语义一致 → ``test_assign_speaker_modes``；
- 无效驱动/音色/跨书角色不部分写入 → ``test_update_voice_validates_before_write``、
  ``test_cross_book_character_is_rejected``。
"""
from __future__ import annotations

import os

import pytest

from services.character_voice_service import (
    CharacterConflictError,
    CharacterNotFoundError,
    CharacterVoiceError,
    CharacterVoiceService,
)
from src.server.deps import init_deps, reset_deps
from storage.repository import AnalysisRepository
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store


@pytest.fixture
def ctx(tmp_path):
    store_ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    deps = init_deps(
        db_path=store_ctx["db_path"],
        cache_dir=str(tmp_path / "cache"),
        store=store_ctx["store"],
    )
    events: list[tuple[str, object]] = []
    store = store_ctx["store"]

    def service(**kwargs) -> CharacterVoiceService:
        options = dict(
            store=store,
            driver_manager=deps.driver_manager,
            repo_factory=lambda: AnalysisRepository(store.db_path),
            playback=None,
            current_driver_id=lambda: deps.current_driver_id,
            emit=lambda event, data=None: events.append((event, data)),
        )
        options.update(kwargs)
        return CharacterVoiceService(**options)

    yield {"service": service, "store": store, "deps": deps, "events": events,
           "db_path": store_ctx["db_path"]}
    reset_deps()


def _characters(ctx):
    return ctx["store"].get_characters(BOOK_ID)


def _first_character(ctx) -> dict:
    return _characters(ctx)[0]


def _make_character(ctx, name: str, voice: str = "") -> int:
    repo = AnalysisRepository(ctx["db_path"])
    try:
        character_id = repo.get_or_create_character(BOOK_ID, name, canonical_name=name)
    finally:
        repo.close()
    if voice:
        ctx["store"].update_character_voice(BOOK_ID, name, voice, "edge-tts", None)
    return character_id


# ── 音色更新：先校验再写 ────────────────────────────────────────────
def test_update_voice_validates_before_write(ctx):
    service = ctx["service"]()
    character = _first_character(ctx)

    with pytest.raises(CharacterVoiceError):
        service.update_voice(BOOK_ID, character["id"], "no-such-driver", "v1")
    with pytest.raises(CharacterVoiceError):
        service.update_voice(BOOK_ID, character["id"], "edge-tts", "   ")
    with pytest.raises(CharacterVoiceError):
        service.update_voice(
            BOOK_ID, character["id"], "edge-tts", "v1", {"x": 1} if False else "bad"  # type: ignore[arg-type]
        )
    with pytest.raises(CharacterNotFoundError):
        service.update_voice(BOOK_ID, 99_999, "edge-tts", "v1")

    assert _first_character(ctx)["voice_id"] == character["voice_id"], "校验失败不得写入"


def test_update_voice_writes_character_and_voice_map(ctx):
    service = ctx["service"]()
    character = _first_character(ctx)

    updated = service.update_voice(
        BOOK_ID, character["id"], "edge-tts", "zh-CN-TestNeural", {"rate": 1}
    )
    assert updated["voice_id"] == "zh-CN-TestNeural"
    assert updated["driver"] == "edge-tts"
    assert updated["voice_params"] == {"rate": 1}

    speaker = character.get("canonical_name") or character["name"]
    voice_map = ctx["store"].get_voice_map(BOOK_ID)
    assert voice_map[speaker]["voice_id"] == "zh-CN-TestNeural"
    assert any(name == "playback_plan_invalidated" for name, _ in ctx["events"])


# ── 自动分配只填空 ──────────────────────────────────────────────────
def test_list_characters_includes_aliases(ctx):
    """P4-06：别名随角色列表下发；没有别名的角色给空数组（不返回 None）。"""
    repo = AnalysisRepository(ctx["db_path"])
    try:
        character = _first_character(ctx)
        repo.add_alias(character["id"], "阿耀", "nickname", 1.0, "test")
    finally:
        repo.close()
    listed = ctx["service"]().list_characters(BOOK_ID)
    target = next(row for row in listed if row["id"] == character["id"])
    assert "阿耀" in target["aliases"]
    other = next(row for row in listed if row["id"] != character["id"])
    assert other["aliases"] == []


def test_auto_assign_only_fills_empty(ctx):
    manual_id = _make_character(ctx, "人工角色", voice="manual-voice")
    empty_id = _make_character(ctx, "待配音角色")

    result = ctx["service"]().auto_assign_missing(BOOK_ID)

    by_id = {row["id"]: row for row in _characters(ctx)}
    assert by_id[manual_id]["voice_id"] == "manual-voice", "人工音色不得被覆盖"
    assert by_id[empty_id]["voice_id"], "空音色应被自动补上"
    assigned_ids = {item["characterId"] for item in result["assigned"]}
    assert manual_id not in assigned_ids
    assert empty_id in assigned_ids

    # 再跑一次：已填空，不应再分配（幂等）
    assert ctx["service"]().auto_assign_missing(BOOK_ID)["assigned"] == []


# ── 改名保留声音 ────────────────────────────────────────────────────
def test_rename_preserves_voice(ctx):
    character_id = _make_character(ctx, "旧名字", voice="voice-keep")
    service = ctx["service"]()

    renamed = service.rename_character(BOOK_ID, character_id, "新名字")

    assert renamed["name"] == "新名字"
    assert renamed["voice_id"] == "voice-keep"
    voice_map = ctx["store"].get_voice_map(BOOK_ID)
    assert "新名字" in voice_map and voice_map["新名字"]["voice_id"] == "voice-keep"
    assert "旧名字" not in voice_map


def test_rename_rejects_duplicate_name(ctx):
    first = _make_character(ctx, "张三")
    _make_character(ctx, "李四")
    with pytest.raises(CharacterConflictError):
        ctx["service"]().rename_character(BOOK_ID, _make_character(ctx, "王五"), "张三")
    assert ctx["store"].get_characters(BOOK_ID)[0]["id"] == first


# ── 人工归属：三种 mode 语义一致 ────────────────────────────────────
def _first_segment(ctx) -> dict:
    """取第一条对白分段，并把三段坐标拼成 segment_id（仓库里只存分量）。"""
    repo = AnalysisRepository(ctx["db_path"])
    try:
        segments = repo.get_segments(BOOK_ID)
    finally:
        repo.close()
    dialogue = [row for row in segments if row.get("type") == "dialogue"]
    assert dialogue, "种子库应至少有一条对白分段"
    row = dict(dialogue[0])
    row["segment_id"] = (
        f"ch{row['chapter_index']}:p{row['para_index']}:s{row['span_index']}"
    )
    return row


def test_assign_speaker_modes(ctx):
    service = ctx["service"]()
    segment = _first_segment(ctx)
    segment_id = segment["segment_id"]
    character_id = _make_character(ctx, "归属角色")

    service.assign_speaker(BOOK_ID, segment_id, "character", character_id=character_id)
    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment_id)
        assert row["speaker_id"] == character_id
        assert row["speaker_source"] == "manual"
    finally:
        repo.close()

    service.assign_speaker(BOOK_ID, segment_id, "clear")
    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment_id)
        assert row["speaker_source"] != "manual"
    finally:
        repo.close()

    service.assign_speaker(BOOK_ID, segment_id, "new", name="新角色")
    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment_id)
        created = repo.get_character(row["speaker_id"])
        assert created and created["name"] == "新角色"
    finally:
        repo.close()

    with pytest.raises(CharacterVoiceError):
        service.assign_speaker(BOOK_ID, segment_id, "new", name="  ")
    with pytest.raises(CharacterVoiceError):
        service.assign_speaker(BOOK_ID, segment_id, "bogus")


def test_assign_new_to_unknown_segment_leaves_no_character(ctx):
    """mode="new" 先建角色再写归属：分段不存在时不得留下孤儿角色。"""
    service = ctx["service"]()
    before = {row["name"] for row in _characters(ctx)}

    with pytest.raises(CharacterNotFoundError):
        service.assign_speaker(BOOK_ID, "ch999:p0:s0", "new", name="孤儿角色")

    after = {row["name"] for row in _characters(ctx)}
    assert after == before, "分段不存在时角色表不得新增"


def test_cross_book_character_is_rejected(ctx):
    service = ctx["service"]()
    segment = _first_segment(ctx)

    ctx["store"].add_book("other-book", "别的书", str(ctx["deps"].store.db_path))
    repo = AnalysisRepository(ctx["db_path"])
    try:
        foreign_id = repo.get_or_create_character(
            "other-book", "外来角色", canonical_name="外来角色"
        )
    finally:
        repo.close()

    with pytest.raises(CharacterNotFoundError):
        service.assign_speaker(
            BOOK_ID, segment["segment_id"], "character", character_id=foreign_id
        )
    with pytest.raises(CharacterNotFoundError):
        service.update_voice(BOOK_ID, foreign_id, "edge-tts", "v1")

    repo = AnalysisRepository(ctx["db_path"])
    try:
        row = repo.resolve_segment(BOOK_ID, segment["segment_id"])
        assert row["speaker_id"] != foreign_id, "跨书角色不得部分写入"
    finally:
        repo.close()
