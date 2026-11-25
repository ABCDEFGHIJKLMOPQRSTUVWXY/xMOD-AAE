# -*- coding: utf-8 -*-
"""Unit tests for the playback controller's wait-for-synthesis logic.

The original design blocked the GUI thread up to 5 s waiting for the first
chunk's ``ready_event`` and then gave up silently if synthesis took longer
(which happens with MiMo/Edge TTS on a cold cache). These tests pin the new
behaviour: playback waits asynchronously and starts the moment the chunk
becomes ready, and synthesis failures surface as an explicit error instead of
silent silence.

No real audio device is used: ``AudioPlayer``/``pygame.mixer.music`` and the
preload thread are replaced with lightweight stubs.
"""
import threading

import pytest

# 桌面端独占：无 Qt/pygame 的环境（P5-02）跳过，而不是收集失败；P5-06 退役时删除本文件。
pytest.importorskip("pygame", reason="Qt/pygame 桌面端测试；P5-06 退役")
pytest.importorskip("PyQt6.QtCore", reason="Qt 桌面端测试；P5-06 退役")

import pygame  # noqa: E402
from PyQt6.QtCore import QCoreApplication  # noqa: E402

from player.playback_controller import PlaybackController
from tts_engine.segment_builder import ChunkInfo


# ── stubs ──────────────────────────────────────────────────────────

class _FakeMusic:
    def __init__(self):
        self.loaded = []
        self.volume = None

    def set_endevent(self, eventtype):
        pass

    def load(self, path):
        self.loaded.append(path)

    def play(self):
        pass

    def pause(self):
        pass

    def unpause(self):
        pass

    def stop(self):
        pass

    def unload(self):
        pass

    def set_volume(self, volume):
        self.volume = volume


class _FakeEvent:
    def __init__(self):
        self.events = []

    def get(self):
        out, self.events = self.events, []
        return out

    def clear(self, eventtype=None):
        self.events = []


class _FakeAudioPlayer:
    """Mimics the non-blocking AudioPlayer contract."""
    def __init__(self):
        self.chunks = []
        self.played_indices = []
        self.pause_calls = 0
        self.unpause_calls = 0
        self.stop_calls = 0
        self.volume = None

    def set_chunks(self, chunks):
        self.chunks = chunks

    def play_chunk(self, index):
        if not (0 <= index < len(self.chunks)):
            return False
        chunk = self.chunks[index]
        if getattr(chunk, "failed", False):
            return False
        if chunk.ready_event.is_set() and chunk.mp3_path:
            self.played_indices.append(index)
            return True
        return False

    def pause(self):
        self.pause_calls += 1

    def unpause(self):
        self.unpause_calls += 1

    def stop(self):
        self.stop_calls += 1

    def set_volume(self, volume):
        self.volume = volume


class _FakeQueue:
    def __init__(self):
        self.start_calls = 0
        self.cancel_calls = 0
        self.configured = []

    def cancel(self):
        self.cancel_calls += 1

    def configure(self, chunks, start_index, speed, cache, drivers, default_driver_id):
        self.configured.append((start_index, speed))

    def start(self):
        self.start_calls += 1

    def isRunning(self):
        return False


# ── fixtures ───────────────────────────────────────────────────────

@pytest.fixture(scope="session", autouse=True)
def _qt_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    yield app


@pytest.fixture(autouse=True)
def _patch_pygame(monkeypatch):
    monkeypatch.setattr(pygame.mixer, "music", _FakeMusic())
    monkeypatch.setattr(pygame, "event", _FakeEvent())


@pytest.fixture
def controller(monkeypatch):
    from player import playback_controller as pc

    monkeypatch.setattr(pc, "AudioPlayer", _FakeAudioPlayer)
    ctrl = PlaybackController()
    ctrl._chunk_queue = _FakeQueue()  # never run a real QThread in tests
    try:
        yield ctrl
    finally:
        ctrl.stop()


def _make_chunk(text="你好", ready=False, failed=False) -> ChunkInfo:
    chunk = ChunkInfo(
        text=text,
        voice_id="v1",
        char_start=0,
        char_end=len(text),
    )
    chunk.mp3_path = "/cache/x.mp3" if ready else ""
    chunk.failed = failed
    if ready:
        chunk.ready_event.set()
    return chunk


def _ready(chunk: ChunkInfo):
    chunk.mp3_path = "/cache/x.mp3"
    chunk.ready_event.set()


def _signals(ctrl):
    rec = {
        "chunk_changed": [],
        "state": [],
        "progress": [],
        "finished": [],
        "error": [],
    }
    ctrl.chunk_changed.connect(lambda s, e: rec["chunk_changed"].append((s, e)))
    ctrl.state_changed.connect(lambda p, u: rec["state"].append((p, u)))
    ctrl.progress_updated.connect(lambda i, t: rec["progress"].append((i, t)))
    ctrl.playback_finished.connect(lambda: rec["finished"].append(True))
    ctrl.playback_error.connect(lambda m: rec["error"].append(m))
    return rec


# ── tests ──────────────────────────────────────────────────────────

def test_play_starts_cached_chunk_immediately(controller):
    chunks = [_make_chunk(ready=True), _make_chunk(ready=True)]
    controller.chunks = chunks
    rec = _signals(controller)

    controller.play()

    assert controller.is_playing
    assert controller._waiting_start is None
    assert controller._audio_player.played_indices == [0]
    assert rec["chunk_changed"] == [(0, len("你好"))]


def test_play_waits_for_slow_first_chunk_then_auto_starts(controller):
    chunks = [_make_chunk(ready=False), _make_chunk(ready=False)]
    controller.chunks = chunks
    rec = _signals(controller)

    controller.play()

    # First chunk not synthesised yet: playback must WAIT, not give up.
    assert controller.is_playing
    assert controller._waiting_start == 0
    assert controller._audio_player.played_indices == []
    assert rec["error"] == []

    # Synthesis finishes in the background…
    _ready(chunks[0])
    controller._on_chunk_ready(0)

    assert controller._waiting_start is None
    assert controller._audio_player.played_indices == [0]
    assert rec["chunk_changed"] == [(0, len("你好"))]


def test_ready_for_wrong_index_is_ignored_while_waiting(controller):
    chunks = [_make_chunk(ready=False), _make_chunk(ready=False)]
    controller.chunks = chunks
    controller.play()
    assert controller._waiting_start == 0

    _ready(chunks[1])
    controller._on_chunk_ready(1)

    assert controller._waiting_start == 0
    assert controller._audio_player.played_indices == []


def test_poll_tick_starts_chunk_once_ready(controller):
    chunks = [_make_chunk(ready=False)]
    controller.chunks = chunks
    controller.play()
    assert controller._waiting_start == 0

    _ready(chunks[0])
    controller._on_wait_tick()  # timer path (waiting poll)

    assert controller._waiting_start is None
    assert controller._audio_player.played_indices == [0]


def test_auto_advance_waits_for_next_chunk(controller):
    chunks = [_make_chunk(text="aa", ready=True), _make_chunk(text="bb", ready=False)]
    controller.chunks = chunks
    controller.play()
    assert controller._audio_player.played_indices == [0]

    controller._on_music_finished()

    # Next chunk not ready yet -> wait, then start when ready.
    assert controller._waiting_start == 1
    assert controller._audio_player.played_indices == [0]

    _ready(chunks[1])
    controller._on_chunk_ready(1)

    assert controller._audio_player.played_indices == [0, 1]


def test_playback_completes_at_end_of_chunks(controller):
    chunks = [_make_chunk(text="aa", ready=True)]
    controller.chunks = chunks
    rec = _signals(controller)
    controller.play()

    controller._on_music_finished()

    assert not controller.is_playing
    assert rec["finished"] == [True]
    assert rec["state"][-1] == (False, False)


def test_failed_chunk_emits_error_once_and_stops(controller):
    chunks = [_make_chunk(ready=False)]
    controller.chunks = chunks
    rec = _signals(controller)

    controller.play()
    assert controller._waiting_start == 0

    chunks[0].failed = True
    controller._on_chunk_failed(0)

    assert not controller.is_playing
    assert len(rec["error"]) == 1
    assert "合成失败" in rec["error"][0]

    # Repeated notifications while stopped must not spam the user.
    controller._on_chunk_failed(0)
    assert len(rec["error"]) == 1


def test_next_chunk_skips_to_cached_sibling(controller):
    chunks = [_make_chunk(text="aa", ready=True), _make_chunk(text="bb", ready=True)]
    controller.chunks = chunks
    rec = _signals(controller)

    controller.play()
    controller.next_chunk()

    assert controller.chunk_index == 1
    assert controller._audio_player.played_indices == [0, 1]
    assert controller._waiting_start is None
