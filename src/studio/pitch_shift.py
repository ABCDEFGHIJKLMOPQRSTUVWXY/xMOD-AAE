# -*- coding: utf-8 -*-
"""句级后处理：半音偏移（ffmpeg rubberband）与音量增益。

MiMo 没有数值 pitch 参数 → 句级半音偏移由本地确定性后处理实现：
``ratio = 2 ** (pitchSt / 12)``，``tempo=1`` 保持时长，``formant=preserved``
保持角色音色。本机 ffmpeg 8.0.1-full 已确认包含 rubberband 滤镜；无 ffmpeg
或滤镜不可用时显式失败，绝不静默返回未处理音频。
"""
from __future__ import annotations

import os
import subprocess
import wave

from studio.errors import StudioError
from studio.params import PITCH_RANGE, VOLUME_RANGE

_STDERR_TAIL = 800


def pitch_ratio(pitch_st: float) -> float:
    """半音偏移 → rubberband 的 pitch 倍率。"""
    return 2.0 ** (float(pitch_st) / 12.0)


def build_audio_filter(pitch_st: float, volume_db: float) -> str | None:
    """需要后处理时返回 ffmpeg ``-af`` 表达式；纯默认参数返回 None（跳过后处理）。"""
    pitch = float(pitch_st)
    volume = float(volume_db)
    if pitch < PITCH_RANGE[0] or pitch > PITCH_RANGE[1]:
        raise StudioError(f"半音偏移超出范围（{PITCH_RANGE[0]}..{PITCH_RANGE[1]}）")
    if volume < VOLUME_RANGE[0] or volume > VOLUME_RANGE[1]:
        raise StudioError(f"音量增益超出范围（{VOLUME_RANGE[0]}..{VOLUME_RANGE[1]}）")
    filters: list[str] = []
    if volume != 0.0:
        filters.append(f"volume={volume}dB")
    if pitch != 0.0:
        ratio = pitch_ratio(pitch)
        filters.append(
            f"rubberband=pitch={ratio:.8f}:tempo=1:formant=preserved:pitchq=quality"
        )
    return ",".join(filters) or None


def _tail(text: str, limit: int = _STDERR_TAIL) -> str:
    cleaned = (text or "").strip()
    return cleaned if len(cleaned) <= limit else "…" + cleaned[-limit:]


def apply_post_processing(
    src_wav: str,
    dst_wav: str,
    *,
    pitch_st: float,
    volume_db: float,
    ffmpeg_path: str = "ffmpeg",
    timeout_sec: int = 180,
) -> None:
    """对 WAV 应用音量/半音后处理并写标准 24kHz mono s16le WAV。失败抛 StudioError。"""
    audio_filter = build_audio_filter(pitch_st, volume_db)
    if audio_filter is None:
        raise StudioError("没有需要执行的后处理（调用方应先判断 build_audio_filter）")
    ffmpeg = (ffmpeg_path or "").strip() or "ffmpeg"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-i",
        src_wav,
        "-vn",
        "-af",
        audio_filter,
        "-ar",
        "24000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        dst_wav,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout_sec)
    except FileNotFoundError as exc:
        raise StudioError(
            "未找到 ffmpeg：后处理（半音偏移/音量）需要 ffmpeg，请在设置里配置 ffmpeg_path",
            code="internal",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise StudioError("后处理超时（ffmpeg）", code="internal") from exc
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")
        raise StudioError(
            f"后处理失败（ffmpeg 退出码 {result.returncode}）：{_tail(stderr)}",
            code="internal",
        )
    if not os.path.isfile(dst_wav) or os.path.getsize(dst_wav) <= 0:
        raise StudioError("后处理未产生有效音频", code="internal")


def wav_duration_ms(path: str) -> int:
    """WAV 的真实时长（毫秒，四舍五入）；非 WAV 抛异常（由调用方转业务错误）。"""
    with wave.open(path, "rb") as reader:
        frames = reader.getnframes()
        rate = reader.getframerate()
    if rate <= 0:
        raise StudioError("WAV 采样率非法", code="internal")
    return int(round(frames * 1000.0 / rate))


def is_wav_bytes(raw: bytes) -> bool:
    """最小 WAV 头校验：RIFF....WAVE。"""
    return (
        isinstance(raw, (bytes, bytearray))
        and len(raw) >= 12
        and bytes(raw[0:4]) == b"RIFF"
        and bytes(raw[8:12]) == b"WAVE"
    )
