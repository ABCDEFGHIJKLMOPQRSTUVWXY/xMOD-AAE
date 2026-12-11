# -*- coding: utf-8 -*-
"""播放端点测试：装载/控制/ack/快照/音频 pending（TestClient + tmp store）。

预载线程被禁用（避免测试中真实联网合成）：chunk 就绪由测试直接操作
session 内部状态模拟。鉴权中间件本身已在 Phase 0 冒烟覆盖。
"""
import os

import pytest
from fastapi.testclient import TestClient

from server.analysis_jobs import DefaultJobPublisher
from src.server.app import create_app
from src.server.config import ServerConfig
from src.server.deps import get_deps, reset_deps
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store


def _ticket(session) -> dict:
    pending = session._pending or {}
    return {
        "sessionId": session.session_id,
        "generation": session.generation,
        "playRequestId": pending.get("playRequestId", ""),
        "audioChunkId": pending.get("audioChunkId", ""),
    }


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
        # 禁用真实合成线程：chunk 就绪由测试手动置位
        session = get_deps().playback
        session._start_preload = lambda s, i: None
        yield client, ctx, session
    ctx["repo"].close()
    ctx["store"].close()
    reset_deps()


def test_state_is_empty_before_load(env):
    client, _ctx, _session = env
    resp = client.get("/api/playback/state")
    assert resp.status_code == 200
    body = resp.json()
    assert body["loaded"] is False
    assert body["totalChunks"] == 0


def test_load_chapter_builds_session(env):
    client, _ctx, session = env
    resp = client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["loaded"] is True
    assert body["chapterIndex"] == 0
    assert body["totalChunks"] == 34  # 与 golden chapter_0 一致
    assert session.chunks and session.chunks[0].voice_id


def test_load_missing_book_404(env):
    client, _ctx, _session = env
    resp = client.post(
        "/api/playback/load", json={"bookId": "nope", "chapterIndex": 0}
    )
    assert resp.status_code == 404


def test_play_waits_and_pause_stop_roundtrip(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )

    resp = client.post("/api/playback/play", json={})
    assert resp.json()["playing"] is True
    assert session._waiting_start == 0  # 冷缓存未合成 → 等待

    resp = client.post("/api/playback/pause")
    assert resp.json()["paused"] is True

    resp = client.post("/api/playback/play", json={})
    assert resp.json()["playing"] is True and resp.json()["paused"] is False

    resp = client.post("/api/playback/stop")
    assert resp.json()["playing"] is False
    assert session._waiting_start is None


def test_ack_ended_advances_after_ready(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    client.post("/api/playback/play", json={})

    # 模拟 chunk0 合成完成 → tick 起播 → 客户端播完 ack
    c0 = session.chunks[0]
    c0.mp3_path = "/fake/x.mp3"
    c0.ready_event.set()
    session._on_wait_tick()
    assert session.chunk_index == 0 and session._waiting_start is None

    # 下一个 chunk 未就绪：ended 后进入等待 1
    client.post("/api/playback/ack/chunk-ended", json={"index": 0, **_ticket(session)})
    assert session.chunk_index == 1
    assert session._waiting_start == 1


def test_audio_endpoint_pending_until_ready(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    resp = client.get(f"/api/audio/books/{BOOK_ID}/chapters/0/chunks/0")
    assert resp.status_code == 404
    assert resp.json() == {"pending": True}
    assert session.audio_path(0) is None


def test_audio_endpoint_serves_ready_file(env):
    """就绪分支：chunk 合成完成后必须返回音频本体（此前只测了 pending 404）。"""
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    audio = os.path.join(session._cache_manager.cache_dir, "ready.mp3")
    with open(audio, "wb") as f:
        f.write(b"\xff\xfb\x90\x00" * 64)

    chunk = session.chunks[0]
    chunk.mp3_path = audio
    chunk.ready_event.set()

    resp = client.get(f"/api/audio/books/{BOOK_ID}/chapters/0/chunks/0")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/mpeg"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.content == b"\xff\xfb\x90\x00" * 64

    # 会话章节不匹配 → 404（防止越权取其他章音频）
    other = client.get(f"/api/audio/books/{BOOK_ID}/chapters/1/chunks/0")
    assert other.status_code == 404


def test_audio_request_cannot_read_replaced_chunk_at_same_index(env, tmp_path):
    client, _ctx, session = env
    client.post("/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0})
    url = f"/api/audio/books/{BOOK_ID}/chapters/0/chunks/0"
    chunk = session.chunks[0]

    def start(label, content):
        path = tmp_path / f"{label}.mp3"
        path.write_bytes(content)
        chunk.mp3_path = str(path)
        chunk.ready_event.set()
        response = client.post("/api/playback/play", json={})
        return {"playRequestId": response.json()["pendingPlayRequestId"]}

    old = start("old", b"previous audio")
    assert client.get(url, params=old).content == b"previous audio"
    client.post("/api/playback/stop")
    current = start("new", b"new audio")

    assert old != current
    assert client.get(url, params=old).status_code == 404
    assert client.get(url, params=current).content == b"new audio"


def test_next_prev_walk_chunks(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    assert client.post("/api/playback/next").json()["chunkIndex"] == 1
    assert client.post("/api/playback/next").json()["chunkIndex"] == 2
    assert client.post("/api/playback/prev").json()["chunkIndex"] == 1
    assert session.chunk_index == 1


def test_prev_at_first_chunk_is_noop(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    assert client.post("/api/playback/prev").json()["chunkIndex"] == 0
    assert session.chunk_index == 0


def test_ack_started_persists_position(env):
    """ack/chunk-started 是唯一写进度的地方：起播即落库，续读才能接上。"""
    client, ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    client.post("/api/playback/play", json={})
    assert client.post(
        "/api/playback/ack/chunk-started", json={"index": 0, **_ticket(session)}
    ).json()["ok"] is True
    assert session.chunk_index == 0
    assert ctx["store"].get_position(BOOK_ID) == (0, 0)

    # 指令已消费后再来一条 ACK：不得改写进度
    stale = client.post(
        "/api/playback/ack/chunk-started", json={"index": 1, **_ticket(session)}
    )
    assert stale.json()["applied"] is False
    assert ctx["store"].get_position(BOOK_ID) == (0, 0)


def test_ack_audio_error_stops_playback(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    client.post("/api/playback/play", json={})
    chunk = session.chunks[0]
    chunk.mp3_path = "/fake/x.mp3"
    chunk.ready_event.set()
    session._on_wait_tick()
    assert session.is_playing is True

    assert client.post(
        "/api/playback/ack/audio-error",
            json={"index": 0, "message": "解码失败", **_ticket(session)},
    ).json()["ok"] is True
    assert session.is_playing is False
    assert "解码失败" in (session.snapshot().error or "")



def test_seek_out_of_range_rejected(env):
    client, _ctx, session = env
    client.post(
        "/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0}
    )
    total = session.snapshot().total_chunks
    resp = client.post("/api/playback/seek", json={"index": 999})
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "越界" in detail
    assert "999" in detail and str(total) in detail, "越界消息要带上实际范围"


def test_seek_without_loaded_chapter_conflicts(env):
    """未装载章节不是参数错误：回 409，前端据此重新 load（勿报「chunk 越界」）。"""
    client, _ctx, session = env
    assert session.snapshot().loaded is False
    resp = client.post("/api/playback/seek", json={"index": 0})
    assert resp.status_code == 409
    assert "未加载章节" in resp.json()["detail"]


def test_analysis_result_refresh_keeps_session_usable(env):
    """分析落地后会话仍在装载：随后点击定位不得 400「chunk 越界」（事故回归）。

    事故链：apply_results 调 session.unload() → 服务端 chunks 清空、前端快照仍
    loaded=true → ensurePlaybackLoaded 不发 load → seek 撞空章节。
    """
    client, _ctx, session = env
    client.post("/api/playback/load", json={"bookId": BOOK_ID, "chapterIndex": 0})
    assert session.snapshot().loaded is True

    publisher = DefaultJobPublisher(lambda *args: None)
    publisher.apply_results(BOOK_ID, [], get_deps())

    after = session.snapshot()
    assert after.loaded is True, "分析后不得卸载会话（前端快照会 stale）"
    assert after.total_chunks > 0, "必须按新音色重建 chunk 列表"
    resp = client.post("/api/playback/seek", json={"index": 0})
    assert resp.status_code == 200, resp.text


def test_speed_volume_persist(env):
    client, _ctx, session = env
    r = client.post("/api/playback/speed", json={"speed": 1.5})
    assert r.json()["speed"] == 1.5
    r = client.post("/api/playback/volume", json={"volume": 0.3})
    assert r.json()["volume"] == 0.3
    assert session.speed == 1.5
