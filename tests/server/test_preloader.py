# -*- coding: utf-8 -*-
"""preloader 共享合成循环单测（stub cache/driver，验证与 ChunkQueue.run 同语义）。

覆盖：预载窗口、已就绪/已失败跳过、驱动缺失、合成成功/失败回调、
取消中断、注入 sleep=0 与 read_duration=None 的确定性。
"""
import threading

from tts_engine.preloader import synthesize_range
from tts_engine.segment_builder import ChunkInfo


def _chunk(text="你好", ready=False, failed=False, driver_id="edge-tts") -> ChunkInfo:
    c = ChunkInfo(text=text, voice_id="v1", char_start=0, char_end=len(text))
    c.driver_id = driver_id
    c.failed = failed
    c.mp3_path = "/cache/x.mp3" if ready else ""
    if ready:
        c.ready_event.set()
    return c


class _FakeDriver:
    id = "edge-tts"

    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def synthesize(self, text, voice, path, voice_params=None):
        self.calls.append((text, path))
        return self.ok


class _FakeDrivers:
    def __init__(self, drivers=None):
        self.drivers = {d.id: d for d in (drivers or [])}

    def get_driver(self, driver_id):
        return self.drivers.get(driver_id)

    def get_current_driver(self):
        return next(iter(self.drivers.values()), None)


class _FakeCache:
    def __init__(self):
        self.calls = []

    def get_or_synthesize(self, text, voice, speed, synth_fn,
                          driver_id="edge-tts", voice_params=None):
        self.calls.append((text, speed, driver_id))
        path = f"/cache/{len(self.calls)}.mp3"
        return path if synth_fn(text, voice, path, voice_params) else None


def _run(chunks, start_index=0, **kw):
    events = {"ready": [], "failed": []}
    synthesize_range(
        chunks,
        start_index,
        kw.pop("cache", _FakeCache()),
        kw.pop("drivers", _FakeDrivers([_FakeDriver()])),
        kw.pop("default_driver_id", "edge-tts"),
        on_ready=lambda i: events["ready"].append(i),
        on_failed=lambda i: events["failed"].append(i),
        is_cancelled=kw.pop("is_cancelled", None),
        inter_chunk_sleep=kw.pop("inter_chunk_sleep", 0),
        read_duration=kw.pop("read_duration", None),
        **kw,
    )
    return events


# ── 语义：与 ChunkQueue.run 对齐 ─────────────────────────────────
def test_synthesizes_window_from_start_index():
    chunks = [_chunk() for _ in range(8)]
    events = _run(chunks, start_index=2, preload_count=2)
    # 窗口 = [2, 2+1+2) = [2, 5)
    assert events["ready"] == [2, 3, 4]
    for i in (2, 3, 4):
        assert chunks[i].mp3_path and chunks[i].ready_event.is_set()
    assert all(not c.ready_event.is_set() for c in chunks[:2] + chunks[5:])


def test_ready_chunks_emit_without_resynthesis():
    chunks = [_chunk(ready=True), _chunk()]
    cache = _FakeCache()
    events = _run(chunks, cache=cache)
    assert events["ready"] == [0, 1]
    # chunk 0 已缓存：不应再走合成
    assert cache.calls and cache.calls[0][0] == chunks[1].text


def test_already_failed_chunk_keeps_failing():
    chunks = [_chunk(failed=True), _chunk()]
    events = _run(chunks)
    assert events["failed"] == [0]
    assert events["ready"] == [1]
    assert chunks[0].mp3_path == ""


def test_missing_driver_marks_failed():
    chunks = [_chunk()]
    events = _run(chunks, drivers=_FakeDrivers([]))
    assert events["failed"] == [0]
    assert chunks[0].failed is True


def test_synthesis_failure_calls_on_failed_once():
    chunks = [_chunk()]
    events = _run(chunks, drivers=_FakeDrivers([_FakeDriver(ok=False)]))
    assert events["ready"] == []
    assert events["failed"] == [0]
    assert chunks[0].failed is True


def test_cancel_stops_before_next():
    chunks = [_chunk() for _ in range(4)]

    # 第 0 块合成完成（ready_event 置位）后立即取消：应停在窗口起点
    events = _run(chunks, is_cancelled=lambda: chunks[0].ready_event.is_set())
    assert events["ready"] == [0]
    assert all(not c.ready_event.is_set() for c in chunks[1:])


def test_preload_count_bounds_at_list_end():
    chunks = [_chunk() for _ in range(3)]
    events = _run(chunks, start_index=1, preload_count=10)
    assert events["ready"] == [1, 2]


def test_duration_read_injected():
    chunks = [_chunk()]
    seen = []
    events = _run(chunks, read_duration=lambda p: (seen.append(p), 2.5)[1])
    assert events["ready"] == [0]
    assert chunks[0].duration_ms == 2500.0
    assert seen


# ── 缓存上限：预载循环必须触发淘汰（回归：曾是死代码）────────────
def test_preload_enforces_cache_size_limit(tmp_path):
    """每次合成后调用 enforce_size_limit，缓存不越界增长。"""
    from tts_engine.cache_manager import CacheManager

    limit_bytes = 300  # 略小于单块音频体积，迫使旧文件被淘汰

    def _synth(text, voice, output_path, voice_params=None):
        with open(output_path, "wb") as f:
            f.write(b"\x00" * 400)
        return True

    class _RecordingCache(CacheManager):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.enforce_calls = 0

        def enforce_size_limit(self):
            self.enforce_calls += 1
            return super().enforce_size_limit()

    cache = _RecordingCache(str(tmp_path), max_size_mb=limit_bytes / (1024 * 1024))
    chunks = [_chunk(text=f"第{i}句") for i in range(3)]
    _run(chunks, cache=cache, preload_count=3)

    assert cache.enforce_calls == 3, "预载循环未在每次合成后执行缓存淘汰"
    remaining = sum(
        len(open(c.mp3_path, "rb").read()) for c in chunks if c.mp3_path
    )
    assert remaining <= limit_bytes, f"缓存未被压到上限内: {remaining}B"

