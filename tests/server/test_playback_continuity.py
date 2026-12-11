# -*- coding: utf-8 -*-
"""P3-09：跨章连续播放、恢复位置与独立试听。

- 最后一句只触发一次下一章（重复结束 ACK 已被 P3-06 票据挡掉）
- 书末正常结束（``playback_finished``），章末只发 ``chapter_finished``
- 恢复「已确认起播位置」，越界钳制
- 试听复用驱动/缓存，不进入正文队列、不改阅读进度、错误不污染正文
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.server.app import create_app
from src.server.config import ServerConfig
from src.server.deps import get_deps, reset_deps
from src.server.playback import PlaybackSession, SessionChunk
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

MP3_BYTES = b"\xff\xfb\x90\x00" * 60


def _chunk(index: int) -> SessionChunk:
    chunk = SessionChunk(index=index, para_index=0, start=0, end=4, text=f"t{index}",
                         driver_id="edge-tts", voice_id="v1")
    chunk.mp3_path = f"/cache/{index}.mp3"
    chunk.ready_event.set()
    return chunk


def _view(title: str, chunks: int = 1) -> dict:
    return {
        "bookId": "book-a", "chapterIndex": 0, "title": title, "totalChapters": 3,
        "revisionId": "rev", "revisionKind": "legacy", "paragraphs": [],
        "chunks": [
            {"index": i, "paraIndex": 0, "start": 0, "end": 4, "text": f"t{i}",
             "driver": "edge-tts", "voiceId": "v1", "voiceParams": None}
            for i in range(chunks)
        ],
    }


@pytest.fixture
def session():
    events: list[tuple[str, object]] = []
    playback = PlaybackSession(emit=lambda e, d=None: events.append((e, d)),
                               start_preload=lambda _s, _i: None)
    yield playback, events
    with playback._lock:
        playback.stop_locked()


def _play_last_chunk(session, chunks_count=1, total_chapters=2):
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(i) for i in range(chunks_count)],
                          total_chapters=total_chapters)
    playback.play()
    return playback


def _end(playback, index):
    pending = playback._pending or {}
    ticket = {
        "sessionId": playback.session_id,
        "generation": playback.generation,
        "playRequestId": pending.get("playRequestId", ""),
        "audioChunkId": pending.get("audioChunkId", ""),
    }
    return playback.apply_ack("ended", index, ticket)


def _last_ticket(events) -> dict:
    """取最后一条 play 指令的票据（新客户端用它回 ACK；旧客户端走无票路径）。"""
    payload = [data for name, data in events if name == "play"][-1]
    return {
        "sessionId": payload["sessionId"],
        "generation": payload["generation"],
        "playRequestId": payload["playRequestId"],
        "audioChunkId": payload["audioChunkId"],
    }


# ── 章末 / 书末 ─────────────────────────────────────────────────────
def test_chapter_auto_advances_once(session):
    playback, events = session
    loaded: list[int] = []

    def loader(book_id, chapter_index):
        loaded.append(chapter_index)
        return _view("第二章")

    playback.configure(None, None, advance_chapter=loader)
    _play_last_chunk(session, chunks_count=1, total_chapters=2)
    ticket = _last_ticket(events)

    assert playback.apply_ack("ended", 0, ticket)["applied"] is True
    assert playback.chapter_index == 1, "末句应自动续到下一章"
    assert playback.is_playing is True, "续章后应继续播放"
    names = [name for name, _ in events]
    assert names.count("chapter_finished") == 1
    assert names.index("chapter_finished") < names.index("chapters_changed"), (
        "章末事件必须先于换章事件（前端据此收尾旧章）"
    )
    next_state = next(data for name, data in events[names.index("chapters_changed") + 1 :]
                      if name == "state_changed")
    assert next_state["playing"] is True
    assert (next_state["bookId"], next_state["chapterIndex"], next_state["chapterTitle"]) == (
        "book-a", 1, "第二章"
    )
    assert next_state["chunkIndex"] == 0 and next_state["totalChunks"] == 1
    assert next_state["version"] < next(data["version"] for name, data in events
                                        if name == "buffering")
    assert loaded == [1]

    # 用上一章的票据重放结束 ACK：不得再推进一章（新代次 + 新指令）
    assert playback.apply_ack("ended", 0, ticket)["applied"] is False
    assert playback.chapter_index == 1
    assert loaded == [1]


def test_book_end_finishes_without_chapter_event(session):
    playback, events = session
    playback.configure(None, None, advance_chapter=lambda *_: _view("不该被加载"))
    _play_last_chunk(session, chunks_count=1, total_chapters=1)

    assert _end(playback, 0)["applied"] is True
    names = [name for name, _ in events]
    assert "playback_finished" in names
    assert "chapter_finished" not in names, "书末不应发章末事件"
    assert playback.is_playing is False


def test_loader_failure_falls_back_to_book_end(session):
    playback, events = session

    def boom(book_id, chapter_index):
        raise FileNotFoundError("下一章丢失")

    playback.configure(None, None, advance_chapter=boom)
    _play_last_chunk(session, chunks_count=1, total_chapters=2)

    assert _end(playback, 0)["applied"] is True
    names = [name for name, _ in events]
    assert "playback_finished" in names
    assert "chapter_finished" not in names, "下一章读不到时不得先发章末事件"
    assert playback.chapter_index == 0
    assert playback.is_playing is False


def test_loader_empty_chapter_falls_back_to_book_end(session):
    """章末事件只在下一章成功装载后才发：空章同样按书末收尾。"""
    playback, events = session
    playback.configure(
        None, None, advance_chapter=lambda *_: _view("空章", chunks=0)
    )
    _play_last_chunk(session, chunks_count=1, total_chapters=2)

    assert _end(playback, 0)["applied"] is True
    names = [name for name, _ in events]
    assert "playback_finished" in names
    assert "chapter_finished" not in names
    assert playback.is_playing is False


def test_resume_position_is_clamped(session):
    playback, _events = session
    playback.load_chapter("book-a", 0, "第一章", [_chunk(i) for i in range(3)],
                          start_index=2, total_chapters=1)
    assert playback.chunk_index == 2

    playback.load_chapter("book-a", 0, "第一章", [_chunk(i) for i in range(3)],
                          start_index=99, total_chapters=1)
    assert playback.chunk_index == 2, "越界位置钳制到最后一句"


# ── 端点：恢复位置 + 试听 ──────────────────────────────────────────
class _StubDriver:
    id = "edge-tts"

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls = 0

    def synthesize(self, text, voice, output_path, voice_params=None, retries=3):
        self.calls += 1
        if not self.ok:
            return False
        with open(output_path, "wb") as handle:
            handle.write(MP3_BYTES)
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    reset_deps()
    app = create_app(ServerConfig(port=0, token=""), db_path=ctx["db_path"], cache_dir=str(tmp_path))
    with TestClient(app) as client:
        session_obj = get_deps().playback
        session_obj._start_preload = lambda _s, _i: None
        yield client, session_obj, ctx
    ctx["repo"].close()
    ctx["store"].close()
    reset_deps()


def test_load_resumes_stored_chunk(env):
    client, _session, ctx = env
    ctx["store"].update_position(BOOK_ID, 0, 2)

    body = client.post("/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}).json()

    assert body["chunkIndex"] == 2, "同章应恢复已确认的起播位置"
    assert body["totalChunks"] >= 3


def test_preview_reuses_cache_without_touching_playback(env, monkeypatch):
    client, session_obj, _ctx = env
    driver = _StubDriver()
    monkeypatch.setattr(get_deps().driver_manager, "get_driver", lambda driver_id: driver)

    resp = client.post("/api/audio/preview", json={"text": "试听文本", "voiceId": "v1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["chunkId"]) == 32 and body["cached"] is False
    assert body["url"] == f"/api/audio/cache/{body['chunkId']}"

    audio = client.get(body["url"])
    assert audio.status_code == 200 and audio.content

    again = client.post("/api/audio/preview", json={"text": "试听文本", "voiceId": "v1"}).json()
    assert again["cached"] is True and driver.calls == 1, "同键应命中缓存"

    snapshot = session_obj.snapshot()
    assert snapshot.loaded is False, "试听不得装载正文"
    assert snapshot.error is None, "试听不得写正文错误"


def test_preview_errors_are_isolated(env, monkeypatch):
    client, session_obj, _ctx = env

    bad_driver = client.post(
        "/api/audio/preview", json={"text": "x", "voiceId": "v1", "driver": "nope"}
    )
    assert bad_driver.status_code == 400
    assert bad_driver.json()["code"] == "invalid_request"

    monkeypatch.setattr(
        get_deps().driver_manager, "get_driver", lambda driver_id: _StubDriver(ok=False)
    )
    failed = client.post("/api/audio/preview", json={"text": "y", "voiceId": "v1"})
    assert failed.status_code == 502
    assert failed.json()["code"] == "provider_unavailable"
    assert session_obj.snapshot().error is None, "试听失败不得污染正文错误"


def test_preview_rejects_path_traversal(env):
    client, _session, _ctx = env
    assert client.get("/api/audio/cache/..%2f..%2fetc%2fpasswd").status_code == 404
    assert client.get("/api/audio/cache/not-a-key").status_code == 404
