from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
import time
import uuid
from collections.abc import Callable

from tts_engine.audio_result import (
    CACHE_KEY_VERSION,
    AudioResult,
    extension_of,
    is_playable,
    read_duration_ms,
)
from tts_engine.drivers.mimo_driver import get_voice_description


class _KeyLock:
    """per-key 合成锁 + 引用计数（最后一个使用者离开时回收）。"""

    __slots__ = ("lock", "refs")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.refs = 0


class CacheManager:
    """TTS 音频缓存（P3-07 起为「规范键 + 去重 + 原子发布 + 使用中保护」）。

    行为要点：

    - **规范键**：``v2|driver|voice|params|text`` 的 md5（32 位十六进制）。**不含 speed**：
      变速是浏览器播放速率，不该让同一句话重新合成；旧键（含 speed）仍可命中，
      见 :meth:`_candidate_paths`。
    - **去重**：同一键并发合成由 per-key 锁串行化，后到者直接吃缓存。
    - **原子发布**：驱动写到同目录临时文件，校验非空后再 ``os.replace`` 到最终路径；
      失败/空产物只留日志，不会留下“半截文件”冒充缓存。
    - **使用中保护**：播放中的文件被 ``mark_in_use`` 标记，清理/淘汰会跳过它。
    """

    def __init__(self, cache_dir: str, max_size_mb: int = 500, file_ext: str = "mp3"):
        """Initialize cache manager.

        Args:
            cache_dir: Path to cache directory (e.g. %APPDATA%/xMOD-AAE/cache/)
            max_size_mb: Maximum cache size in MB
            file_ext: Default audio extension for cached files (e.g. "mp3").
        """
        self.cache_dir = cache_dir
        self.max_size_mb = max_size_mb
        self.file_ext = str(file_ext).lstrip(".")
        self._lock = threading.Lock()
        self._key_locks: dict[str, _KeyLock] = {}
        self._in_use: dict[str, int] = {}
        os.makedirs(cache_dir, exist_ok=True)

    # ── 缓存键 ────────────────────────────────────────────────────
    def get_cache_key(
        self,
        text: str,
        voice: str,
        speed: float = 1.0,
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> str:
        """规范缓存键：md5("v<版本>|driver|voice|params|text")。

        ``speed`` 参数保留在签名里（调用方仍按老口径传），但**不参与**键：
        纯浏览器变速不改变音频内容，P3-07 起不再触发重合成。
        """
        params_json = json.dumps(voice_params or {}, ensure_ascii=False, sort_keys=True)
        version = f"v{CACHE_KEY_VERSION}"
        if driver_id == "mimo" and get_voice_description(voice_params):
            version += "-mimo-voicedesign-verbatim"
        content = f"{version}|{driver_id}|{voice}|{params_json}|{text}"
        return hashlib.md5(content.encode("utf-8")).hexdigest()

    def get_legacy_cache_key(
        self,
        text: str,
        voice: str,
        speed: float,
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> str:
        """P3-07 之前的键（含 speed）：只用于旧缓存命中查询，不再写入新文件。"""
        params_json = json.dumps(voice_params or {}, ensure_ascii=False, sort_keys=True)
        content = f"{driver_id}|{voice}|{params_json}|{text}|{speed:.1f}"
        return hashlib.md5(content.encode("utf-8")).hexdigest()

    def get_cached_path(
        self,
        text: str,
        voice: str,
        speed: float,
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> str:
        """规范键对应的期望路径（文件不一定存在）。"""
        key = self.get_cache_key(text, voice, speed, driver_id, voice_params)
        return os.path.join(self.cache_dir, f"{key}.{self.file_ext}")

    def _paths_for_key(self, key: str) -> list[str]:
        paths = [os.path.join(self.cache_dir, f"{key}.{self.file_ext}")]
        wav_sibling = os.path.join(self.cache_dir, f"{key}.wav")
        if wav_sibling not in paths:
            paths.append(wav_sibling)
        return paths

    def _candidate_paths(
        self,
        text: str,
        voice: str,
        speed: float,
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> list[str]:
        """规范键路径 + 旧键路径（两种扩展名），用于兼容旧缓存。"""
        candidates = self._paths_for_key(
            self.get_cache_key(text, voice, speed, driver_id, voice_params)
        )
        if driver_id == "mimo" and get_voice_description(voice_params):
            # 旧请求启用了文本润色，产物可能读的是改写后的句子。
            return candidates
        legacy = self._paths_for_key(
            self.get_legacy_cache_key(text, voice, speed, driver_id, voice_params)
        )
        for path in legacy:
            if path not in candidates:
                candidates.append(path)
        return candidates

    @staticmethod
    def _first_existing(paths: list[str]) -> str | None:
        for path in paths:
            if is_playable(path):
                try:
                    # 只刷新访问时间（淘汰按最近使用）。mtime 必须保留文件实际写入
                    # 时间：命中时一并改 mtime 会把旧文件伪装成「刚合成的新文件」，
                    # 排查缓存/合成故障时直接误导（2026-11-26 实际踩到）。
                    os.utime(path, (time.time(), os.path.getmtime(path)))
                except OSError:
                    pass
                return path
        return None

    def exists(
        self,
        text: str,
        voice: str,
        speed: float,
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> bool:
        """Check if a cache entry exists (含旧键与 .wav 降级兄弟)."""
        return self._first_existing(
            self._candidate_paths(text, voice, speed, driver_id, voice_params)
        ) is not None

    # ── 合成 / 取用 ──────────────────────────────────────────────
    def get_or_synthesize_result(
        self,
        text: str,
        voice: str,
        speed: float,
        synthesize_fn: Callable[[str, str, str, dict | None], bool],
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> AudioResult:
        """命中缓存或合成一次，返回统一的 :class:`AudioResult`。"""
        key = self.get_cache_key(text, voice, speed, driver_id, voice_params)
        candidates = self._candidate_paths(text, voice, speed, driver_id, voice_params)

        hit = self._first_existing(candidates)
        if hit is not None:
            return self._result_for(hit, key, driver_id, voice, cached=True)

        lock = self._key_lock(key)
        with lock:
            hit = self._first_existing(candidates)  # 等锁期间别人可能已合成
            if hit is not None:
                return self._result_for(hit, key, driver_id, voice, cached=True)

            final_path = os.path.join(self.cache_dir, f"{key}.{self.file_ext}")
            temp_path = f"{final_path}.{uuid.uuid4().hex[:8]}.tmp"
            try:
                synthesized = synthesize_fn(text, voice, temp_path, voice_params)
            except Exception as exc:  # noqa: BLE001 - 驱动异常属于失败结果
                self._cleanup(temp_path)
                return AudioResult(
                    None,
                    driver_id=driver_id,
                    voice_id=voice,
                    cache_key=key,
                    error=f"{type(exc).__name__}: {exc}",
                )

            source, fmt = self._resolve_output(temp_path)
            if not synthesized or source is None:
                self._cleanup(temp_path)
                return AudioResult(
                    None,
                    driver_id=driver_id,
                    voice_id=voice,
                    cache_key=key,
                    error="synthesis_failed" if not synthesized else "empty_output",
                )

            target = os.path.join(self.cache_dir, f"{key}.{fmt}")
            try:
                os.replace(source, target)
            except OSError as exc:
                self._cleanup(temp_path)
                return AudioResult(
                    None,
                    driver_id=driver_id,
                    voice_id=voice,
                    cache_key=key,
                    error=f"publish_failed: {type(exc).__name__}",
                )
            self._cleanup(temp_path)
            return self._result_for(target, key, driver_id, voice, cached=False)

    def get_or_synthesize(
        self,
        text: str,
        voice: str,
        speed: float,
        synthesize_fn: Callable[[str, str, str, dict | None], bool],
        driver_id: str = "edge-tts",
        voice_params: dict | None = None,
    ) -> str | None:
        """向后兼容包装：只要路径（失败返回 None）。新代码请用 *_result。"""
        result = self.get_or_synthesize_result(
            text, voice, speed, synthesize_fn, driver_id, voice_params
        )
        return result.path if result.ok else None

    def _result_for(
        self, path: str, key: str, driver_id: str, voice: str, *, cached: bool
    ) -> AudioResult:
        return AudioResult(
            path=path,
            format=extension_of(path),
            duration_ms=read_duration_ms(path),
            driver_id=driver_id,
            voice_id=voice,
            cache_key=key,
            cached=cached,
        )

    def _resolve_output(self, temp_path: str) -> tuple[str | None, str]:
        """驱动产物 → (真实路径, 格式)：主路径按约定扩展名，其次 .wav 兄弟。"""
        if is_playable(temp_path):
            return temp_path, self.file_ext
        wav_sibling = os.path.splitext(temp_path)[0] + ".wav"
        if is_playable(wav_sibling):
            return wav_sibling, "wav"
        return None, ""

    @staticmethod
    def _cleanup(temp_path: str) -> None:
        """清掉本次临时文件及其 .wav 兄弟（失败路径不留残骸）。"""
        for path in (temp_path, os.path.splitext(temp_path)[0] + ".wav"):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    @contextlib.contextmanager
    def _key_lock(self, key: str):
        """按 key 串行化合成；引用计数归零即回收，不让锁表随书长无限增长。"""
        with self._lock:
            entry = self._key_locks.get(key)
            if entry is None:
                entry = _KeyLock()
                self._key_locks[key] = entry
            entry.refs += 1
        try:
            with entry.lock:
                yield
        finally:
            with self._lock:
                entry.refs -= 1
                if entry.refs <= 0:
                    self._key_locks.pop(key, None)

    # ── 使用中保护（播放期不被淘汰/清空）────────────────────────
    def mark_in_use(self, path: str | None) -> None:
        if not path:
            return
        with self._lock:
            self._in_use[path] = self._in_use.get(path, 0) + 1

    def release(self, path: str | None) -> None:
        if not path:
            return
        with self._lock:
            remaining = self._in_use.get(path, 0) - 1
            if remaining > 0:
                self._in_use[path] = remaining
            else:
                self._in_use.pop(path, None)

    def is_in_use(self, path: str) -> bool:
        with self._lock:
            return self._in_use.get(path, 0) > 0

    # ── 清理 / 统计 ──────────────────────────────────────────────
    def clear_cache(self):
        """Delete all cached files（跳过播放中与临时文件残骸之外的正在写文件）。"""
        with self._lock:
            in_use = set(self._in_use)
            entries = self._cache_entries()
        for entry in entries:
            if not self._is_cache_file(entry):
                continue
            full_path = os.path.join(self.cache_dir, entry)
            if full_path in in_use:
                continue
            try:
                os.remove(full_path)
            except OSError:
                pass

    def get_cache_size_mb(self) -> float:
        """Get current cache size in MB."""
        total = 0
        with self._lock:
            entries = self._cache_entries()
        for entry in entries:
            if self._is_cache_file(entry):
                full_path = os.path.join(self.cache_dir, entry)
                try:
                    total += os.path.getsize(full_path)
                except OSError:
                    pass
        return total / (1024 * 1024)

    def enforce_size_limit(self):
        """Delete oldest cache files if cache exceeds max_size_mb（跳过使用中）。"""
        with self._lock:
            in_use = set(self._in_use)
            entries = self._cache_entries()

        stats = []
        for entry in entries:
            if not self._is_cache_file(entry):
                continue
            full_path = os.path.join(self.cache_dir, entry)
            if full_path in in_use:
                continue
            try:
                atime = os.path.getatime(full_path)
                size = os.path.getsize(full_path)
                stats.append((atime, size, full_path))
            except OSError:
                pass

        stats.sort(key=lambda item: item[0])
        total_size = sum(item[1] for item in stats)
        target_size = self.max_size_mb * 1024 * 1024

        for _atime, size, full_path in stats:
            if total_size <= target_size:
                break
            try:
                os.remove(full_path)
                total_size -= size
            except OSError:
                pass

    def _cache_entries(self) -> list[str]:
        """缓存目录条目；目录被外部删除时视为空（统计/清理不得抛异常）。"""
        try:
            return list(os.listdir(self.cache_dir))
        except (FileNotFoundError, NotADirectoryError):
            return []

    def _is_cache_file(self, entry: str) -> bool:
        """True for files belonging to this cache (configured ext or .wav sibling).

        临时文件（``<key>.<ext>.<token>.tmp``）不算缓存，既不参与统计也不会被淘汰
        —— 它们正被某个合成线程写。
        """
        if entry.endswith(".tmp"):
            return False
        if not os.path.isfile(os.path.join(self.cache_dir, entry)):
            return False
        return entry.endswith(f".{self.file_ext}") or entry.endswith(".wav")
