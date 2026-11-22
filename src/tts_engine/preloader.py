# -*- coding: utf-8 -*-
"""TTS 合成预载核心（从 player/chunk_queue.run 抽取，双端共享）。

- PyQt ``ChunkQueue.run`` 与 Web 无头预载（``src/server/playback.py`` 经
  ``asyncio.to_thread``）复用同一个合成循环，避免双份语义漂移；
- 纯 Python，不依赖 PyQt/FastAPI，只约定回调接口：

    on_ready(index)    —— chunk 音频文件已就绪（mp3_path + ready_event 已设）
    on_failed(index)   —— 合成失败（重试后仍无产物；chunk.failed 已置位）

语义与 ``ChunkQueue.run`` 逐行一致（详见 docstring 底部）：
    - 只处理 [start_index, start_index + 1 + preload_count) 窗口；
    - 已失败/已就绪的 chunk 直接回调不重复合成；
    - 每次实际合成后短暂 sleep（可注入为 0，测试/服务端用）。
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from typing import Any


def _mutagen_duration(path: str) -> float:
    """按扩展名读取音频时长（秒）；失败返回 0。"""
    try:
        ext = os.path.splitext(path)[1].lower()
        if ext == ".wav":
            from mutagen.wave import WAVE

            return float(WAVE(path).info.length)
        from mutagen.mp3 import MP3

        return float(MP3(path).info.length)
    except Exception:
        return 0.0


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
        cache_manager: 提供 ``get_or_synthesize(text, voice, speed,
            synthesize_fn, driver_id=..., voice_params=...) -> path|None``。
        driver_manager: 提供 ``get_driver(driver_id)``（None 回退当前驱动）。
        on_ready / on_failed: 就绪/失败回调（index）。
        is_cancelled: 取消探针（缺省永不取消）。
        inter_chunk_sleep: 每次实际合成后的节流间隔（Qt 线程 0.15s；
            测试/无头传 0）。
        read_duration: 时长读取函数（缺省 mutagen 按扩展名读取；传 None 跳过）。
    """
    cancelled = is_cancelled or (lambda: False)
    end = min(start_index + 1 + preload_count, len(chunks))

    for i in range(start_index, end):
        if cancelled():
            break

        chunk = chunks[i]

        if getattr(chunk, "failed", False):
            if on_failed:
                on_failed(i)
            continue

        if chunk.ready_event.is_set() and chunk.mp3_path:
            if on_ready:
                on_ready(i)
            continue

        driver = _resolve_driver(chunk, driver_manager, default_driver_id)
        if driver is None:
            chunk.failed = True
            if on_failed:
                on_failed(i)
            continue

        path = cache_manager.get_or_synthesize(
            chunk.text,
            chunk.voice_id,
            speed,
            driver.synthesize,
            driver_id=driver.id,
            voice_params=chunk.voice_params,
        )

        if path and not cancelled():
            chunk.mp3_path = path
            if read_duration is not None:
                try:
                    chunk.duration_ms = read_duration(path) * 1000.0
                except Exception:
                    chunk.duration_ms = 0.0
            chunk.ready_event.set()
            if on_ready:
                on_ready(i)
        elif not cancelled():
            # 合成重试后仍失败：标记 chunk，让上层显式报错而非永久等待
            chunk.failed = True
            if on_failed:
                on_failed(i)

        if not cancelled() and inter_chunk_sleep:
            time.sleep(inter_chunk_sleep)

        # 每次实际合成后按上限淘汰旧文件：CacheManager 自身的 max_size_mb
        # 此前无任何生产调用点，缓存会无界增长（扫描确认的死代码）。
        if not cancelled():
            try:
                cache_manager.enforce_size_limit()
            except Exception:
                # 淘汰失败不得影响播放链路（只读文件系统/权限等）
                pass


def _resolve_driver(chunk: Any, driver_manager: Any, default_driver_id: str):
    if driver_manager is None:
        return None
    driver_id = getattr(chunk, "driver_id", "") or default_driver_id
    driver = driver_manager.get_driver(driver_id)
    if driver is None:
        driver = driver_manager.get_current_driver()
    return driver
