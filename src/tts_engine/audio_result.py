# -*- coding: utf-8 -*-
"""统一音频结果（P3-07）。

一次合成/一次缓存命中的结果必须是**可判定的事实**而不是裸路径：真实落盘路径、
实际格式（mp3/wav 取决于 ffmpeg 是否可用）、时长、产生它的驱动与音色、缓存键、
是否命中缓存、失败原因。上层（预载、播放、试听、P3-09）据此决定事件与状态，
不再各自 ``mutagen`` 猜扩展名。
"""
from __future__ import annotations

import os
from dataclasses import dataclass

# 缓存键内容版本：改“什么算同一个音频”的语义时 +1（旧键仍可命中，见 CacheManager）
CACHE_KEY_VERSION = 2

AUDIO_FORMATS = ("mp3", "wav", "m4a", "ogg")


@dataclass(frozen=True)
class AudioResult:
    """一次音频获取的结果（``path is None`` 表示失败，``error`` 说明原因）。"""

    path: str | None
    format: str = ""
    duration_ms: float = 0.0
    driver_id: str = ""
    voice_id: str = ""
    cache_key: str = ""
    cached: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.path is not None and self.error is None

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "format": self.format,
            "durationMs": round(self.duration_ms, 1),
            "driverId": self.driver_id,
            "voiceId": self.voice_id,
            "cacheKey": self.cache_key,
            "cached": self.cached,
            "error": self.error,
        }


def is_playable(path: str | None) -> bool:
    """文件存在且非空。空文件一律当失败（ffmpeg/网络中断的典型残骸）。"""
    if not path:
        return False
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def extension_of(path: str | None) -> str:
    if not path:
        return ""
    return os.path.splitext(path)[1].lower().lstrip(".")


def resolve_actual_path(output_path: str, default_format: str = "") -> tuple[str | None, str]:
    """合成产物的真实路径与格式：主路径优先，其次同键 ``.wav`` 兄弟（ffmpeg 缺失）。"""
    if is_playable(output_path):
        return output_path, (extension_of(output_path) or default_format)
    wav_sibling = os.path.splitext(output_path)[0] + ".wav"
    if is_playable(wav_sibling):
        return wav_sibling, "wav"
    return None, ""


def read_duration_ms(path: str | None) -> float:
    """按扩展名读取时长（毫秒）；失败返回 0（不抛异常）。"""
    if not path:
        return 0.0
    try:
        ext = extension_of(path)
        if ext == "wav":
            from mutagen.wave import WAVE

            return float(WAVE(path).info.length) * 1000.0
        if ext in ("mp3", "m4a", "ogg"):
            from mutagen import File as MutagenFile

            info = MutagenFile(path)
            if info is not None and getattr(info, "info", None) is not None:
                return float(info.info.length) * 1000.0
    except Exception:  # noqa: BLE001 - 时长只是信息，读不到不算失败
        return 0.0
    return 0.0
