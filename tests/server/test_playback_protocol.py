# -*- coding: utf-8 -*-
"""P3-06 播放协议：四标识、ACK 票据与幂等、单活动标签页、单调版本。

四条完成条件：

- A 书第 0 句切到 B 书第 0 句后旧 ACK 无效 → ``test_stale_ack_after_switch_is_ignored``；
- 重复结束不跳两句 → ``test_duplicate_end_ack_does_not_skip``；
- 暂停/停止/seek 状态明确 → ``test_seek_and_stop_bump_generation``；
- 非活动标签页无权推进正文 → ``test_non_active_tab_cannot_advance``（端点级 409）。

Qt 侧 ``test_playback_controller.py`` 的通用行为已在 ``tests/server/test_playback.py`` 逐条
移植；本文件只补协议层。
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from src.server.app import create_app
from src.server.config import ServerConfig
from src.server.deps import get_deps, reset_deps
from src.server.playback import PlaybackSession, SessionChunk
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store
from tts_engine.cache_manager import CacheManager

MP3_BYTES = b"\xff\xfb\x90\x00" * 60


def _chunk(index: int = 0, ready: bool = True) -> SessionChunk:
    chunk = SessionChunk(
        index=index,
        para_index=0,
        start=0,
        end=4,
        text=f"文本{index}",
        driver_id="edge-tts",
        voice_id="v1",
    )
    if ready:
        chunk.mp3_path = f"/cache/{index}.mp3"
        chunk.ready_event.set()
    return chunk


@pytest.fixture
def session(tmp_path):
    events: list[tuple[str, object]] = []
    playback = PlaybackSession(
        emit=lambda event, data=None: events.append((event, data)),
        start_preload=lambda _session, _index: None,
    )
    playback.configure(CacheManager(str(tmp_path)), None)
    yield playback, events
    with playback._lock:
        playback.stop_locked()


def _ticket_from(session: PlaybackSession, events) -> dict:
    payload = [data for name, data in events if name == "play"][-1]
    assert isinstance(payload, dict)
    return {
        "sessionId": payload["sessionId"],
        "generation": payload["generation"],
        "playRequestId": payload["playRequestId"],
        "audioChunkId": payload["audioChunkId"],
    }


# ── 四标识 / 版本 ───────────────────────────────────────────────────
def test_play_instruction_carries_four_identifiers(session):
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])

    playback.play()

    payload = [data for name, data in events if name == "play"][-1]
    assert payload["index"] == 0
    for key in ("sessionId", "generation", "playRequestId", "audioChunkId", "version"):
        assert payload[key] not in (None, ""), f"指令缺少 {key}"
    assert len(payload["audioChunkId"]) == 32, "音频标识应是规范缓存键"
    snapshot = playback.snapshot().to_dict()
    assert snapshot["sessionId"] == payload["sessionId"]
    assert snapshot["generation"] == payload["generation"]
    assert snapshot["pendingPlayRequestId"] == payload["playRequestId"]


def test_versions_are_monotonic(session):
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0), _chunk(1)])
    playback.play()
    ticket = _ticket_from(playback, events)
    playback.apply_ack("started", 0, ticket)
    playback.apply_ack("ended", 0, ticket)

    versions = [data["version"] for _name, data in events if isinstance(data, dict)]
    assert versions == sorted(versions)
    assert len(set(versions)) == len(versions), "版本必须严格递增"
    assert playback.snapshot().version >= versions[-1]


def test_seek_and_stop_bump_generation(session):
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0), _chunk(1), _chunk(2)])
    playback.play()
    first = playback.generation

    assert playback.seek_to_chunk(2) is True
    assert playback.generation > first, "seek 必须开新代次"

    middle = playback.generation
    playback.stop()
    assert playback.generation > middle, "stop 必须开新代次"
    assert playback.snapshot().pending_play_request_id is None


# ── ACK 票据 ────────────────────────────────────────────────────────
def test_ack_without_instruction_is_rejected(session):
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])
    outcome = playback.apply_ack(
        "ended",
        0,
        {"sessionId": playback.session_id, "generation": playback.generation,
         "playRequestId": "nope", "audioChunkId": ""},
    )
    assert outcome["applied"] is False
    assert outcome["reason"] == "stale_instruction"


class _PositionStore:
    """进度存储桩：只记录写入，用来断言非法 ACK 不落库。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, int]] = []

    def update_position(self, book_id: str, chapter_index: int, chunk_index: int) -> None:
        self.calls.append((book_id, chapter_index, chunk_index))


def test_started_ack_out_of_range_is_rejected(session):
    """started ACK 的 index 必须落在当前章节范围内，且不得写进度。"""
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])
    store = _PositionStore()
    playback.bind_store(store)
    playback.play()
    ticket = _ticket_from(playback, events)

    outcome = playback.apply_ack("started", 999, ticket)

    assert outcome["applied"] is False
    assert outcome["reason"] == "invalid_index"
    assert playback.chunk_index == 0, "越界 ACK 不得改写当前句"
    assert store.calls == [], "越界 ACK 不得落进阅读进度"


def test_started_ack_must_match_pending_index(session):
    """票据相符但 index 与待确认指令不一致：旧指令遗留，拒绝。"""
    playback, events = session
    playback.load_chapter(
        "book-a", 0, "第一章", [_chunk(0), _chunk(1), _chunk(2)]
    )
    playback.play()  # play 指令指向第 0 句
    ticket = _ticket_from(playback, events)

    outcome = playback.apply_ack("started", 1, ticket)

    assert outcome["applied"] is False
    assert outcome["reason"] == "stale_instruction"
    assert playback.chunk_index == 0


def test_ticketless_started_ack_rejected_after_retirement(session):
    """P5-06 关闭过渡窗口：无票据的 ACK 一律拒绝，不推进正文。"""
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])
    playback.play()

    outcome = playback.apply_ack("started", 5)

    assert outcome["applied"] is False
    assert outcome["reason"] == "legacy_ack_rejected"
    assert playback.chunk_index == 0


def test_started_ack_persists_position_via_public_store_binding(session):
    """进度存储经 bind_store() 公共入口绑定后可写（不再直改 _store）。"""
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])
    store = _PositionStore()
    playback.bind_store(store)
    playback.play()
    ticket = _ticket_from(playback, events)

    outcome = playback.apply_ack("started", 0, ticket)

    assert outcome["applied"] is True
    assert store.calls == [("book-a", 0, 0)]


def test_unload_clears_loaded_state_and_invalidates_ack(session):
    """卸载（删书）必须经公共入口一次清干净，旧票据 ACK 一律失效。"""
    playback, events = session
    playback.load_chapter(
        "book-a", 0, "第一章", [_chunk(0), _chunk(1)], total_chapters=3
    )
    playback.play()
    ticket = _ticket_from(playback, events)

    playback.unload()

    snapshot = playback.snapshot()
    assert snapshot.loaded is False
    assert snapshot.book_id is None
    assert snapshot.chunk_index == 0
    assert snapshot.total_chunks == 0
    assert snapshot.playing is False and snapshot.paused is False
    assert playback.chunks == []
    assert playback.total_chapters == 0
    assert playback.chapter_title == ""
    assert "stop" in [name for name, _ in events]
    assert playback.apply_ack("started", 0, ticket)["applied"] is False
    assert playback.apply_ack("ended", 0, ticket)["applied"] is False


def test_duplicate_end_ack_does_not_skip(session):
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0), _chunk(1), _chunk(2)])
    playback.play()
    ticket = _ticket_from(playback, events)

    first = playback.apply_ack("ended", 0, ticket)
    assert first["applied"] is True
    assert playback.chunk_index == 1

    second = playback.apply_ack("ended", 0, ticket)
    assert second["applied"] is False
    assert playback.chunk_index == 1, "重复结束 ACK 不能跳两句"


def test_stale_ack_after_switch_is_ignored(session):
    playback, events = session
    playback.load_chapter("book-a", 0, "A 书第一章", [_chunk(0), _chunk(1)])
    playback.play()
    stale = _ticket_from(playback, events)

    # 切到 B 书第 0 句（新会话 + 新代次）
    playback.load_chapter("book-b", 0, "B 书第一章", [_chunk(0)])
    playback.play()

    outcome = playback.apply_ack("ended", 0, stale)
    assert outcome["applied"] is False
    assert playback.chunk_index == 0, "旧 ACK 不得推进新会话"
    assert playback.book_id == "book-b"


def test_tampered_ticket_is_rejected(session):
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0), _chunk(1)])
    playback.play()
    ticket = _ticket_from(playback, events)
    ticket["playRequestId"] = "forged"

    outcome = playback.apply_ack("ended", 0, ticket)
    assert outcome["applied"] is False
    assert playback.chunk_index == 0


def test_ticketless_ack_rejected_after_retirement(session):
    """关闭过渡窗口后，缺票的结束 ACK 不再推进章节。"""
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0), _chunk(1)])
    playback.play()

    outcome = playback.apply_ack("ended", 0)
    assert outcome["applied"] is False
    assert outcome["reason"] == "legacy_ack_rejected"
    assert playback.chunk_index == 0


def test_client_claim_and_takeover(session):
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])

    assert playback.claim_client("tab-a") is True
    assert playback.active_client_id == "tab-a"
    assert playback.claim_client("tab-b") is False
    assert playback.client_allowed("tab-b") is False

    assert playback.claim_client("tab-b", takeover=True) is True
    assert playback.active_client_id == "tab-b"
    assert playback.client_allowed("tab-a") is False


def test_takeover_broadcasts_active_client(session):
    """接管必须广播新的活动客户端：旧标签页据此停止本地音频（P4 复核）。"""
    playback, events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(0)])
    playback.play()
    assert playback.claim_client("tab-a") is True

    assert playback.claim_client("tab-b", takeover=True) is True
    playback.broadcast_state()

    state = [data for name, data in events if name == "state_changed"][-1]
    assert isinstance(state, dict)
    assert state["activeClientId"] == "tab-b"
    # 代次已递增：旧标签页的 ACK 票据随之后失效
    assert state["generation"] == playback.generation

# ── 端点级：头、409、ack 结果 ────────────────────────────────────────
@pytest.fixture
def env(tmp_path):
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    reset_deps()
    app = create_app(
        ServerConfig(port=0, token=""),
        db_path=ctx["db_path"],
        cache_dir=str(tmp_path),
    )
    with TestClient(app) as client:
        session_obj = get_deps().playback
        session_obj._start_preload = lambda _session, _index: None
        yield client, session_obj
    ctx["repo"].close()
    ctx["store"].close()
    reset_deps()


def _load_and_play(client, session_obj, headers):
    resp = client.post(
        "/api/playback/load",
        json={"bookId": BOOK_ID, "chapterIndex": 0},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    # 手动让第 0 句就绪（不跑真实合成线程），再起播
    chunk = session_obj.chunks[0]
    chunk.mp3_path = "/cache/manual.mp3"
    chunk.ready_event.set()
    resp = client.post("/api/playback/play", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_non_active_tab_cannot_advance(env):
    client, session_obj = env
    tab_a = {"X-Client-Id": "tab-a"}
    tab_b = {"X-Client-Id": "tab-b"}

    snapshot = _load_and_play(client, session_obj, tab_a)
    assert snapshot["activeClientId"] == "tab-a"

    blocked = client.post("/api/playback/seek", json={"index": 0}, headers=tab_b)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "conflict"

    blocked_ack = client.post(
        "/api/playback/ack/chunk-started", json={"index": 0}, headers=tab_b
    )
    assert blocked_ack.status_code == 409

    takeover = client.post("/api/playback/takeover", json={"clientId": "tab-b"})
    assert takeover.status_code == 200
    assert takeover.json()["activeClientId"] == "tab-b"

    stale = client.post("/api/playback/seek", json={"index": 0}, headers=tab_a)
    assert stale.status_code == 409, "接管后旧标签页不得再推进正文"


def test_ack_endpoint_reports_applied_flag(env):
    client, session_obj = env
    headers = {"X-Client-Id": "tab-a"}
    snapshot = _load_and_play(client, session_obj, headers)
    ticket = {
        "sessionId": snapshot["sessionId"],
        "generation": snapshot["generation"],
        "playRequestId": snapshot["pendingPlayRequestId"],
        "audioChunkId": "",
    }

    applied = client.post(
        "/api/playback/ack/chunk-started",
        json={"index": 0, **ticket},
        headers=headers,
    )
    assert applied.status_code == 200
    assert applied.json()["applied"] is True

    forged = client.post(
        "/api/playback/ack/chunk-ended",
        json={"index": 0, **{**ticket, "playRequestId": "forged"}},
        headers=headers,
    )
    assert forged.status_code == 200
    assert forged.json()["applied"] is False
    assert forged.json()["reason"] == "stale_instruction"


def test_state_snapshot_carries_protocol_fields(env):
    client, session_obj = env
    headers = {"X-Client-Id": "tab-a"}
    _load_and_play(client, session_obj, headers)

    body = client.get("/api/playback/state").json()
    assert body["sessionId"]
    assert body["generation"] >= 1
    assert body["version"] >= 1
    assert body["activeClientId"] == "tab-a"
    assert body["pendingPlayRequestId"]
