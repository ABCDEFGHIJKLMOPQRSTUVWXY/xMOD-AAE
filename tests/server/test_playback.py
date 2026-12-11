# -*- coding: utf-8 -*-
"""PlaybackSession 语义测试（逐条移植 test_playback_controller.py）。

无头会话不启动真实预载线程：注入 no-op ``start_preload``，测试手动置
chunk 就绪/失败并回调 ``_on_chunk_ready/_on_chunk_failed``（等价于 Qt 侧
queue 信号 + 轮询 tick 的驱动方式）。事件经 emit 录制。
"""
import pytest

from src.server.playback import PlaybackSession, SessionChunk


def _ticket(session) -> dict:
    """当前待确认指令的票据（P5-06 后缺票一律拒绝）。"""
    pending = session._pending or {}
    return {
        "sessionId": session.session_id,
        "generation": session.generation,
        "playRequestId": pending.get("playRequestId", ""),
        "audioChunkId": pending.get("audioChunkId", ""),
    }


def _chunk(index=0, text="你好", ready=False, failed=False,
           driver_id="edge-tts") -> SessionChunk:
    c = SessionChunk(
        index=index,
        para_index=0,
        start=0,
        end=len(text),
        text=text,
        driver_id=driver_id,
        voice_id="v1",
    )
    c.failed = failed
    if ready:
        _ready(c)
    return c


def _ready(chunk: SessionChunk):
    chunk.mp3_path = "/cache/x.mp3"
    chunk.ready_event.set()


_ENVELOPE = {"sessionId", "generation", "version"}


def _event(event: dict, expected: dict, dynamic: tuple[str, ...] = ()) -> None:
    """精确断言事件字段集：信封 + 期望字段 + 显式声明的动态字段。

    多一个意外字段也算契约漂移（子集断言会把它放过去）。
    """
    assert set(event) == _ENVELOPE | set(expected) | set(dynamic), event
    assert all(event.get(key) == value for key, value in expected.items())


# ── 契约：SessionChunk 字段名须与预载核心 ChunkInfo 一致 ───────────
def test_session_chunk_carries_driver_id_from_view():
    """回归：view 的 ``driver`` 必须落到 ``SessionChunk.driver_id``。

    预载核心按 ``getattr(chunk, "driver_id", "")`` 解析驱动；字段名写错会
    静默回落默认引擎，MiMo 音色被送进 edge-tts 合成（曾实际发生）。
    """
    from src.server.playback import chunks_from_view

    chunks = chunks_from_view(
        {
            "chunks": [
                {
                    "index": 0,
                    "paraIndex": 0,
                    "start": 0,
                    "end": 4,
                    "text": "你好呀",
                    "driver": "mimo",
                    "voiceId": "Chloe",
                    "voiceParams": {"voice_description": "青年男性，语速快"},
                }
            ]
        }
    )
    assert chunks[0].driver_id == "mimo"


def test_preloader_resolves_session_chunk_driver_not_default():
    """回归：预载核心必须按 chunk 自带驱动选择，而非回落默认引擎。"""
    from tts_engine.preloader import _resolve_driver

    class _Driver:
        def __init__(self, id):
            self.id = id

    class _Manager:
        def __init__(self):
            self.edge = _Driver("edge-tts")
            self.mimo = _Driver("mimo")

        def get_driver(self, driver_id):
            return {"edge-tts": self.edge, "mimo": self.mimo}.get(driver_id)

        def get_current_driver(self):
            return self.edge

    manager = _Manager()
    chunk = _chunk(text="你好", driver_id="mimo")
    driver = _resolve_driver(chunk, manager, default_driver_id="edge-tts")
    assert driver is manager.mimo, (
        "SessionChunk 的 driver_id 未被预载核心识别，已回落默认驱动"
    )


class _Events:
    def __init__(self):
        self.items: list[tuple[str, dict]] = []

    def __call__(self, event, data):
        self.items.append((event, data))

    def names(self):
        return [e for e, _ in self.items]

    def by(self, name):
        return [d for e, d in self.items if e == name]


@pytest.fixture
def events():
    return _Events()


@pytest.fixture
def session(events):
    s = PlaybackSession(emit=events, start_preload=lambda sess, idx: None)
    yield s
    with s._lock:
        s.stop_locked()


# ── 语义 1：已缓存首播立即起播 ──────────────────────────────────
def test_play_starts_cached_chunk_immediately(session, events):
    session.chunks = [_chunk(ready=True), _chunk(index=1, ready=True)]
    session.play()

    assert session.is_playing
    assert session._waiting_start is None
    assert len(events.by("chunk_changed")) == 1
    _event(
        events.by("chunk_changed")[0],
        {"index": 0, "paraIndex": 0, "start": 0, "end": 2},
    )
    assert events.by("play")[0]["index"] == 0


# ── 语义 2：慢首播等待 → 就绪自动起播 ────────────────────────────
def test_play_waits_for_slow_first_chunk_then_auto_starts(session, events):
    chunks = [_chunk(ready=False), _chunk(index=1, ready=False)]
    session.chunks = chunks
    session.play()

    assert session.is_playing
    assert session._waiting_start == 0
    assert events.by("play") == []
    assert "buffering" in events.names()

    _ready(chunks[0])
    session._on_chunk_ready(0)

    assert session._waiting_start is None
    assert session.chunk_index == 0
    assert events.by("play")[0]["index"] == 0


# ── 语义 3：等待时 wrong-index ready 忽略 ─────────────────────────
def test_ready_for_wrong_index_is_ignored_while_waiting(session, events):
    chunks = [_chunk(ready=False), _chunk(index=1, ready=False)]
    session.chunks = chunks
    session.play()
    assert session._waiting_start == 0

    _ready(chunks[1])
    session._on_chunk_ready(1)

    assert session._waiting_start == 0
    assert events.by("play") == []


# ── 语义 4：就绪后 tick 重试路径起播 ─────────────────────────────
def test_poll_tick_starts_chunk_once_ready(session, events):
    chunks = [_chunk(ready=False)]
    session.chunks = chunks
    session.play()
    assert session._waiting_start == 0

    _ready(chunks[0])
    session._on_wait_tick()

    assert session._waiting_start is None
    assert events.by("play")[0]["index"] == 0


# ── 语义 5：播完自动进下一句（未就绪则等）────────────────────────
def test_auto_advance_waits_for_next_chunk(session, events):
    chunks = [_chunk(text="aa", ready=True), _chunk(index=1, text="bb", ready=False)]
    session.chunks = chunks
    session.play()
    assert events.by("play")[0]["index"] == 0

    session.apply_ack("ended", 0, _ticket(session))

    assert session._waiting_start == 1
    assert len(events.by("play")) == 1
    play = events.by("play")[0]
    _event(
        play,
        {
            "index": 0,
            "url": f"/api/audio/books//chapters/0/chunks/0?playRequestId={play['playRequestId']}",
            "rate": 1.0,
        },
        dynamic=("playRequestId", "audioChunkId"),
    )

    _ready(chunks[1])
    session._on_chunk_ready(1)

    assert events.by("play")[-1]["index"] == 1


# ── 语义 6：末尾收尾 ─────────────────────────────────────────────
def test_playback_completes_at_end_of_chunks(session, events):
    chunks = [_chunk(text="aa", ready=True)]
    session.chunks = chunks
    session.play()

    session.apply_ack("ended", 0, _ticket(session))

    assert not session.is_playing
    assert events.by("playback_finished") == [None]
    _event(
        events.by("state_changed")[-1],
        {"playing": False, "paused": False, "activeClientId": "", "bookId": None,
         "chapterIndex": 0, "chapterTitle": "", "chunkIndex": 0, "totalChunks": 1},
    )


# ── 语义 7：失败只报一次并停播 ───────────────────────────────────
def test_failed_chunk_emits_error_once_and_stops(session, events):
    chunks = [_chunk(ready=False)]
    session.chunks = chunks
    session.play()
    assert session._waiting_start == 0

    chunks[0].failed = True
    session._on_chunk_failed(0)

    assert not session.is_playing
    errs = events.by("playback_error")
    assert len(errs) == 1
    assert "合成失败" in errs[0]["message"]

    # 停播后重复通知不得重复报错
    session._on_chunk_failed(0)
    assert len(events.by("playback_error")) == 1


# ── 语义 8：next 跳缓存兄弟 / prev 回退 ─────────────────────────
def test_next_chunk_skips_to_cached_sibling(session, events):
    chunks = [_chunk(text="aa", ready=True), _chunk(index=1, text="bb", ready=True)]
    session.chunks = chunks
    session.play()
    session.next_chunk()

    assert session.chunk_index == 1
    assert events.by("play")[-1]["index"] == 1
    assert session._waiting_start is None


def test_prev_chunk_goes_back(session, events):
    chunks = [_chunk(ready=True), _chunk(index=1, ready=True)]
    session.chunks = chunks
    session.play()
    session.next_chunk()
    session.prev_chunk()

    assert session.chunk_index == 0
    assert events.by("play")[-1]["index"] == 0


def test_seek_to_unready_waits_then_plays(session, events):
    chunks = [_chunk(ready=True), _chunk(index=1, ready=False), _chunk(index=2, ready=True)]
    session.chunks = chunks
    session.play()

    assert session.seek_to_chunk(1) is True
    assert session.chunk_index == 1
    assert session._waiting_start == 1

    _ready(chunks[1])
    session._on_chunk_ready(1)
    assert session._waiting_start is None
    assert events.by("play")[-1]["index"] == 1

    assert session.seek_to_chunk(99) is False


# ── 语义 9：stop/seek 清理；再次 play 重试复位 ───────────────────
def test_stop_clears_waiting_and_state(session, events):
    chunks = [_chunk(ready=False)]
    session.chunks = chunks
    session.play()
    assert session._waiting_start == 0

    session.stop()

    assert session._waiting_start is None
    assert not session.is_playing and not session.is_paused
    _event(
        events.by("state_changed")[-1],
        {"playing": False, "paused": False, "activeClientId": "", "bookId": None,
         "chapterIndex": 0, "chapterTitle": "", "chunkIndex": 0, "totalChunks": 1},
    )


def test_retry_after_failure_resets_guard_and_failed_flag(session, events):
    chunks = [_chunk(ready=False)]
    session.chunks = chunks
    session.play()
    chunks[0].failed = True
    session._on_chunk_failed(0)
    assert len(events.by("playback_error")) == 1

    # 文件迟到（缓存补上）后用户再次 play：失败标记复位 → 可正常起播
    _ready(chunks[0])
    session.play()

    assert not chunks[0].failed
    assert session.is_playing
    assert events.by("play")[-1]["index"] == 0
    assert len(events.by("playback_error")) == 1


def test_audio_error_ack_surfaces_once(session, events):
    chunks = [_chunk(text="aa", ready=True)]
    session.chunks = chunks
    session.play()

    session.apply_ack("audio_error", 0, _ticket(session), "boom")
    assert not session.is_playing
    errs = events.by("playback_error")
    assert len(errs) == 1
    assert "boom" in errs[0]["message"]


# ── 快照 ─────────────────────────────────────────────────────────
def test_snapshot_reflects_state(session):
    session.chunks = [_chunk(text="aa", ready=True)]
    session.play()
    snap = session.snapshot()
    assert snap.loaded is False  # 未 load_chapter：book_id 空
    assert snap.playing is True
    assert snap.speed == 1.0

    session.pause()
    snap = session.snapshot()
    assert snap.paused is True


def test_stale_ended_ack_ignored_after_seek(session, events):
    chunks = [_chunk(text="aa", ready=True), _chunk(index=1, text="bb", ready=True)]
    session.chunks = chunks
    session.play()  # 0
    session.seek_to_chunk(1)  # 现在 chunk_index=1
    session.apply_ack("ended", 0, _ticket(session))  # 陈旧结束事件：应被忽略

    assert session.is_playing
    assert session.chunk_index == 1
    assert events.by("play")[-1]["index"] == 1
