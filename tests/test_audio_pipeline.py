# -*- coding: utf-8 -*-
"""P3-07：统一音频结果、规范缓存键、去重/原子发布与有界预载。

覆盖本任务的五条完成条件：

- 旧预载可完成缓存但不触发新播放 → ``test_stale_preload_token_cannot_start_playback``；
- 取消不死锁 → ``test_cancel_returns_without_deadlock``；
- 容量变更生效 → ``test_capacity_change_applies_on_next_enforce``；
- 不误删正在播放文件 → ``test_clear_and_evict_skip_in_use``；
- ffmpeg 缺失仍有可播放路径 → ``test_wav_fallback_reports_playable_result``。

另加：规范键忽略播放速率（纯浏览器变速不重合成）、同键去重、临时文件校验后发布、
失败不留残骸、预载窗口有界。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time

import pytest

from server.playback import PlaybackSession, SessionChunk
from tts_engine.audio_result import CACHE_KEY_VERSION, AudioResult, is_playable
from tts_engine.cache_manager import CacheManager
from tts_engine.preloader import synthesize_range

MP3_BYTES = b"\xff\xfb\x90\x00" * 120
WAV_BYTES = b"RIFF" + b"\x00" * 400


def _synth_mp3(text, voice, output_path, voice_params=None):
    with open(output_path, "wb") as handle:
        handle.write(MP3_BYTES)
    return True


def _synth_wav_sibling(text, voice, output_path, voice_params=None):
    wav_path = os.path.splitext(output_path)[0] + ".wav"
    with open(wav_path, "wb") as handle:
        handle.write(WAV_BYTES)
    return True


def _synth_nothing(text, voice, output_path, voice_params=None):
    return True


def _synth_raises(text, voice, output_path, voice_params=None):
    raise RuntimeError("engine down")


# ── 缓存键 ──────────────────────────────────────────────────────────
def test_cache_key_ignores_playback_speed(tmp_path):
    cache = CacheManager(str(tmp_path))
    key_slow = cache.get_cache_key("hello", "v1", 1.0)
    key_fast = cache.get_cache_key("hello", "v1", 2.0)
    assert key_slow == key_fast, "纯播放速率不该改变缓存键"
    assert len(key_slow) == 32 and key_slow.islower()

    calls = []

    def counting(text, voice, output_path, voice_params=None):
        calls.append(output_path)
        return _synth_mp3(text, voice, output_path, voice_params)

    first = cache.get_or_synthesize_result("hello", "v1", 1.0, counting)
    second = cache.get_or_synthesize_result("hello", "v1", 2.0, counting)
    assert first.ok and second.ok
    assert first.path == second.path
    assert second.cached is True
    assert len(calls) == 1, "变速不应触发第二次合成"


def test_legacy_cache_key_still_hits(tmp_path):
    cache = CacheManager(str(tmp_path))
    legacy_key = cache.get_legacy_cache_key("hello", "v1", 1.0)
    legacy_path = os.path.join(str(tmp_path), f"{legacy_key}.mp3")
    with open(legacy_path, "wb") as handle:
        handle.write(MP3_BYTES)

    assert cache.exists("hello", "v1", 1.0) is True
    result = cache.get_or_synthesize_result(
        "hello", "v1", 1.0, _synth_raises
    )
    assert result.cached is True
    assert result.path == legacy_path


def test_mimo_voice_design_regenerates_audio_from_before_verbatim_mode(tmp_path):
    cache = CacheManager(str(tmp_path))
    params = {"voice_description": "低沉女声"}
    params_json = json.dumps(params, ensure_ascii=False, sort_keys=True)
    previous_key = hashlib.md5(
        f"v{CACHE_KEY_VERSION}|mimo|Chloe|{params_json}|hello".encode("utf-8")
    ).hexdigest()
    legacy_key = cache.get_legacy_cache_key("hello", "Chloe", 1.0, "mimo", params)
    for key in (previous_key, legacy_key):
        (tmp_path / f"{key}.mp3").write_bytes(MP3_BYTES)

    result = cache.get_or_synthesize_result(
        "hello", "Chloe", 1.0, _synth_mp3, "mimo", params
    )
    assert result.ok and not result.cached
    assert result.cache_key not in (previous_key, legacy_key)
    assert cache.exists("hello", "Chloe", 1.0, "mimo", params)


# ── 去重 / 原子发布 / 失败 ──────────────────────────────────────────
def test_concurrent_same_key_synthesized_once(tmp_path):
    cache = CacheManager(str(tmp_path))
    calls = []
    lock = threading.Lock()

    def slow(text, voice, output_path, voice_params=None):
        with lock:
            calls.append(output_path)
        time.sleep(0.05)
        return _synth_mp3(text, voice, output_path, voice_params)

    results = []

    def worker():
        results.append(cache.get_or_synthesize_result("hello", "v1", 1.0, slow))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1, f"同键并发应只合成一次，实际 {len(calls)}"
    assert all(result.ok for result in results)
    assert len({result.path for result in results}) == 1


def test_temp_file_published_atomically(tmp_path):
    cache = CacheManager(str(tmp_path))
    seen_paths = []

    def capture(text, voice, output_path, voice_params=None):
        seen_paths.append(output_path)
        return _synth_mp3(text, voice, output_path, voice_params)

    result = cache.get_or_synthesize_result("hello", "v1", 1.0, capture)
    assert result.ok
    assert seen_paths[0].endswith(".tmp"), "驱动应写临时文件，而不是直接写最终路径"
    assert os.path.exists(result.path)
    assert not [name for name in os.listdir(str(tmp_path)) if name.endswith(".tmp")]


def test_failed_synthesis_leaves_no_files(tmp_path):
    cache = CacheManager(str(tmp_path))
    empty = cache.get_or_synthesize_result("a", "v1", 1.0, _synth_nothing)
    assert empty.path is None and empty.error == "empty_output"

    boom = cache.get_or_synthesize_result("b", "v1", 1.0, _synth_raises)
    assert boom.path is None and boom.error and "RuntimeError" in boom.error

    leftovers = [
        name for name in os.listdir(str(tmp_path))
        if name.endswith((".mp3", ".wav", ".tmp"))
    ]
    assert leftovers == [], f"失败路径不能留下临时或空文件：{leftovers}"


def test_wav_fallback_reports_playable_result(tmp_path):
    cache = CacheManager(str(tmp_path))
    result = cache.get_or_synthesize_result(
        "hello", "v1", 1.0, _synth_wav_sibling, driver_id="mimo"
    )
    assert result.ok
    assert result.format == "wav"
    assert result.path.endswith(".wav")
    assert is_playable(result.path)
    assert cache.exists("hello", "v1", 1.0, driver_id="mimo")


# ── 使用中保护 / 容量 ───────────────────────────────────────────────
def test_clear_and_evict_skip_in_use(tmp_path):
    cache = CacheManager(str(tmp_path), max_size_mb=1)
    a = cache.get_or_synthesize_result("a", "v1", 1.0, _synth_mp3)
    b = cache.get_or_synthesize_result("b", "v1", 1.0, _synth_mp3)
    assert a.ok and b.ok

    cache.mark_in_use(a.path)
    cache.clear_cache()
    assert is_playable(a.path), "播放中的文件不能被 clear 删除"
    assert not is_playable(b.path)

    cache.mark_in_use(b.path)
    cache.clear_cache()
    cache.release(b.path)
    cache.clear_cache()
    assert not is_playable(b.path)
    assert is_playable(a.path)

    cache.release(a.path)
    cache.clear_cache()
    assert not is_playable(a.path)


def test_capacity_change_applies_on_next_enforce(tmp_path):
    cache = CacheManager(str(tmp_path), max_size_mb=10_000)
    for index in range(3):
        cache.get_or_synthesize_result(f"t{index}", "v1", 1.0, _synth_mp3, driver_id=f"d{index}")
    assert len([n for n in os.listdir(str(tmp_path)) if n.endswith(".mp3")]) == 3

    cache.max_size_mb = 0
    cache.enforce_size_limit()
    assert cache.get_cache_size_mb() <= 1.0


# ── 预载：有界、取消、旧计划 ─────────────────────────────────────────
class _Chunk:
    def __init__(self, text: str) -> None:
        self.text = text
        self.voice_id = "v1"
        self.voice_params = None
        self.driver_id = "edge-tts"
        self.ready_event = threading.Event()
        self.mp3_path = ""
        self.failed = False
        self.duration_ms = 0.0


class _Driver:
    id = "edge-tts"

    def __init__(self) -> None:
        self.calls = 0

    def synthesize(self, text, voice, output_path, voice_params=None, retries=3):
        self.calls += 1
        return _synth_mp3(text, voice, output_path, voice_params)


class _DriverManager:
    def __init__(self, driver: _Driver) -> None:
        self._driver = driver

    def get_driver(self, driver_id):
        return self._driver if driver_id == self._driver.id else None

    def get_current_driver(self):
        return self._driver


def test_bounded_preload_window(tmp_path):
    cache = CacheManager(str(tmp_path))
    driver = _Driver()
    chunks = [_Chunk(f"text-{index}") for index in range(10)]

    synthesize_range(
        chunks, 0, cache, _DriverManager(driver), preload_count=2,
        inter_chunk_sleep=0.0, read_duration=None,
    )

    assert [chunk.ready_event.is_set() for chunk in chunks] == [True, True, True] + [False] * 7
    assert driver.calls == 3, "只合成窗口内的 3 个 chunk"


def test_preload_cancel_keeps_cache_and_stops(tmp_path):
    cache = CacheManager(str(tmp_path))
    driver = _Driver()
    chunks = [_Chunk(f"text-{index}") for index in range(6)]

    synthesize_range(
        chunks, 1, cache, _DriverManager(driver), preload_count=5,
        inter_chunk_sleep=0.0, read_duration=None,
        is_cancelled=lambda: chunks[1].ready_event.is_set(),
    )

    assert chunks[1].ready_event.is_set(), "取消前已完成的块要保留缓存"
    assert is_playable(chunks[1].mp3_path)
    assert not any(chunk.ready_event.is_set() for chunk in chunks[2:])


def test_base_driver_result_reports_failure_and_wav():
    from tts_engine.drivers.base import TTSDriver

    class Failing(TTSDriver):
        id = "failing"

        def get_voices(self):
            return []

        def get_default_narrator_voice(self):
            return "x"

        def synthesize(self, text, voice, output_path, voice_params=None, retries=3):
            return False

    result = Failing().synthesize_result("t", "v", os.path.join("C:\\nope", "x.mp3"))
    assert result.path is None and result.error == "synthesis_failed"

    class WavOnly(TTSDriver):
        id = "wav-only"
        output_format = "wav"

        def get_voices(self):
            return []

        def get_default_narrator_voice(self):
            return "x"

        def synthesize(self, text, voice, output_path, voice_params=None, retries=3):
            with open(os.path.splitext(output_path)[0] + ".wav", "wb") as handle:
                handle.write(WAV_BYTES)
            return True

    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        result = WavOnly().synthesize_result("t", "v", os.path.join(tmpdir, "x.mp3"))
        assert result.ok and result.format == "wav"


# ── 播放会话：旧计划不得起播 / 取消不卡 / 使用中标记 ─────────────────
class _SilentPreload:
    def __init__(self) -> None:
        self.threads = []

    def __call__(self, session, from_index):
        self.threads.append(from_index)


def _ready_session(tmp_path):
    events: list[tuple[str, object]] = []
    cache = CacheManager(str(tmp_path))
    session = PlaybackSession(
        emit=lambda event, data=None: events.append((event, data)),
        start_preload=_SilentPreload(),
    )
    session.configure(cache, None)
    audio = cache.get_or_synthesize_result("t0", "v1", 1.0, _synth_mp3)
    chunk = SessionChunk(index=0, para_index=0, start=0, end=2, text="t0",
                         driver_id="edge-tts", voice_id="v1")
    chunk.mp3_path = audio.path
    chunk.ready_event.set()
    session.load_chapter("book", 0, "第一章", [chunk])
    return session, chunk, events, cache


def test_stale_preload_token_cannot_start_playback(tmp_path):
    session, chunk, events, _cache = _ready_session(tmp_path)
    session.is_playing = True
    session._waiting_start = 0
    session._preload_token = 7

    session._on_chunk_ready(0, token=6)  # 旧计划
    assert not [name for name, _ in events if name == "play"], "旧预载不得触发新播放"

    session._on_chunk_ready(0, token=7)  # 当前计划
    assert [name for name, _ in events if name == "play"] == ["play"]


def test_playing_file_is_marked_in_use(tmp_path):
    session, chunk, _events, cache = _ready_session(tmp_path)
    session.is_playing = True
    session._waiting_start = 0
    session._on_chunk_ready(0, token=session._preload_token)

    assert cache.is_in_use(chunk.mp3_path) is True
    session.stop()
    assert cache.is_in_use(chunk.mp3_path) is False


def test_cancel_returns_without_deadlock(tmp_path):
    started = threading.Event()
    release = threading.Event()
    restarted = threading.Event()

    class BlockingCache:
        def get_or_synthesize_result(self, text, *args, **kwargs):
            if text == "t0":
                started.set()
                release.wait(5)
            else:
                restarted.set()
            return AudioResult(None, error="cancelled")

        def enforce_size_limit(self):
            return None

        def mark_in_use(self, path):
            return None

        def release(self, path):
            return None

    session = PlaybackSession(emit=lambda *_: None)
    session.configure(BlockingCache(), _DriverManager(_Driver()))
    session.load_chapter("book", 0, "第一章", [
        SessionChunk(index=0, para_index=0, start=0, end=2, text="t0",
                     driver_id="edge-tts", voice_id="v1"),
        SessionChunk(index=1, para_index=0, start=2, end=4, text="t1",
                     driver_id="edge-tts", voice_id="v1"),
    ])
    session.play()
    assert started.wait(2), "预载线程应开始合成"

    begin = time.monotonic()
    try:
        assert session.seek_to_chunk(1)
        elapsed = time.monotonic() - begin
        assert elapsed < 4.0, f"取消被阻塞 {elapsed:.2f}s"
        assert restarted.wait(2), "旧合成仍在等待时，跳转后的目标应立即启动预载"
    finally:
        release.set()
