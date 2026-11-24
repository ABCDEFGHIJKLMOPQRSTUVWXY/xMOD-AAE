# -*- coding: utf-8 -*-
"""TTS 合成预载核心（从 player/chunk_queue.run 抽取，双端共享）。

- PyQt ``ChunkQueue.run`` 与 Web 无头预载（``src/server/playback.py``）复用同一个
  合成循环，避免双份语义漂移；
- 纯 Python，不依赖 PyQt/FastAPI，只约定回调接口：

    on_ready(index)    —— chunk 音频文件已就绪（mp3_path + ready_event 已设）
    on_failed(index)   —— 合成失败（重试后仍无产物；chunk.failed 已置位）

P3-07 起的三条约束：

1. **有界**：只处理 ``[start_index, start_index + 1 + preload_count)`` 窗口；
2. **固定计划**：进入循环前把窗口拷成 ``plan``，上层随后替换/清空 chunks 也不会让
   本轮多合成或错序；
3. **取消标记**：每步都查 ``cancelled()``，取消后立即停手但**已写好的缓存保留**——
   旧预载可以完成缓存，但不能触发新播放（起播判定在播放会话里按 token 丢弃）。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

from tts_engine.audio_result import read_duration_ms


def _mutagen_duration(path: str) -> float:
    """按扩展名读取音频时长（秒）；失败返回 0。"""
    return read_duration_ms(path) / 1000.0


def synthesize_range(
    chunks: Sequence[Any],
    start_index: int,
    cache_manager: Any,
    driver_manager: Any,
    default_driver_id: str = "edge-tts",
    *,
    speed: float = 1.0,
    preload_count: int = 5,
    on_ready: Callable[[int], None] | None = None,
    on_failed: Callable[[int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    inter_chunk_sleep: float = 0.15,
    read_duration: Callable[[str], float] | None = _mutagen_duration,
) -> None:
    """合成 [start_index, start_index + 1 + preload_count) 窗口内的 chunks。

    Args:
        chunks: 有序 chunk 列表。每项需具备 ``text/voice_id/voice_params``、
            ``ready_event``（threading.Event）、``mp3_path/failed`` 可变字段；
            可能带 ``driver_id``（未带则回落 default_driver_id）。
        cache_manager: 首选提供 ``get_or_synthesize_result(...) -> AudioResult``；
            只有 ``get_or_synthesize(...) -> path|None`` 时也能工作（兼容旧替身）。
        driver_manager: 提供 ``get_driver(driver_id)``（None 回退当前驱动）。
        on_ready / on_failed: 就绪/失败回调（index）。
        is_cancelled: 取消探针（缺省永不取消）。
        inter_chunk_sleep: 每次实际合成后的节流间隔（Qt 线程 0.15s；测试/无头传 0）。
        read_duration: 时长读取函数（仅在结果不带时长时兜底；传 None 跳过）。
    """
    cancelled = is_cancelled or (lambda: False)
    end = min(start_index + 1 + preload_count, len(chunks))
    plan = [(index, chunks[index]) for index in range(start_index, end)]

    for index, chunk in plan:
        if cancelled():
            break

        if getattr(chunk, "failed", False):
            if on_failed:
                on_failed(index)
            continue

        if chunk.ready_event.is_set() and chunk.mp3_path:
            if on_ready:
                on_ready(index)
            continue

        driver = _resolve_driver(chunk, driver_manager, default_driver_id)
        if driver is None:
            chunk.failed = True
            if on_failed:
                on_failed(index)
            continue

        path, duration_ms = _synthesize(chunk, driver, cache_manager, speed)

        if path and not cancelled():
            chunk.mp3_path = path
            if duration_ms <= 0.0 and read_duration is not None:
                try:
                    duration_ms = read_duration(path) * 1000.0
                except Exception:
                    duration_ms = 0.0
            chunk.duration_ms = duration_ms
            chunk.ready_event.set()
            if on_ready:
                on_ready(index)
        elif not cancelled():
            # 合成重试后仍失败：标记 chunk，让上层显式报错而非永久等待
            chunk.failed = True
            if on_failed:
                on_failed(index)

        if not cancelled() and inter_chunk_sleep:
            time.sleep(inter_chunk_sleep)

        # 每次实际合成后按上限淘汰旧文件；使用中的文件由 CacheManager 自己跳过。
        if not cancelled():
            try:
                cache_manager.enforce_size_limit()
            except Exception:
                # 淘汰失败不得影响播放链路（只读文件系统/权限等）
                pass


def _synthesize(chunk: Any, driver: Any, cache_manager: Any, speed: float):
    """返回 (路径, 时长毫秒)；优先用 P3-07 的统一结果接口。"""
    result_getter = getattr(cache_manager, "get_or_synthesize_result", None)
    if result_getter is not None:
        result = result_getter(
            chunk.text,
            chunk.voice_id,
            speed,
            driver.synthesize,
            driver_id=driver.id,
            voice_params=chunk.voice_params,
        )
        ok = getattr(result, "ok", None)
        if ok is None:
            ok = bool(getattr(result, "path", None))
        path = getattr(result, "path", None) if ok else None
        return path, float(getattr(result, "duration_ms", 0.0) or 0.0)

    path = cache_manager.get_or_synthesize(
        chunk.text,
        chunk.voice_id,
        speed,
        driver.synthesize,
        driver_id=driver.id,
        voice_params=chunk.voice_params,
    )
    return path, 0.0


def _resolve_driver(chunk: Any, driver_manager: Any, default_driver_id: str):
    if driver_manager is None:
        return None
    driver_id = getattr(chunk, "driver_id", "") or default_driver_id
    driver = driver_manager.get_driver(driver_id)
    if driver is None:
        driver = driver_manager.get_current_driver()
    return driver
