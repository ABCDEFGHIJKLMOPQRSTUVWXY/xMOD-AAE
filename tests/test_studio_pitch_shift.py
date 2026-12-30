# -*- coding: utf-8 -*-
"""句级后处理（S-05）：半音偏移/语速/音量的滤镜构造与 ffmpeg 集成（缺 ffmpeg 跳过）。"""
from __future__ import annotations

import math
import struct
import subprocess
import wave

import pytest

from studio.errors import StudioError
from studio.pitch_shift import (
    apply_post_processing,
    build_audio_filter,
    is_wav_bytes,
    pitch_ratio,
    wav_duration_ms,
)
from tests.fixtures.doubles import wav_bytes


def _ffmpeg_ready() -> bool:
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and b"rubberband" in result.stdout


requires_ffmpeg = pytest.mark.skipif(
    not _ffmpeg_ready(), reason="本机 ffmpeg 不含 rubberband 滤镜"
)


def _write(path, raw: bytes):
    path.write_bytes(raw)
    return str(path)


def _estimate_freq(path: str) -> float:
    with wave.open(path, "rb") as reader:
        rate = reader.getframerate()
        channels = reader.getnchannels()
        frames = reader.readframes(reader.getnframes())
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    if channels > 1:
        samples = samples[::channels]
    crossings = 0
    previous = samples[0]
    for value in samples[1:]:
        if previous <= 0 < value:
            crossings += 1
        previous = value
    duration = len(samples) / rate
    return crossings / duration if duration > 0 else 0.0


# ── 纯函数 ──────────────────────────────────────────────────────
def test_pitch_ratio_matches_equal_temperament():
    assert pitch_ratio(0) == pytest.approx(1.0)
    assert pitch_ratio(12) == pytest.approx(2.0)
    assert pitch_ratio(-12) == pytest.approx(0.5)
    assert pitch_ratio(2) == pytest.approx(1.122462, rel=1e-5)


def test_build_audio_filter_defaults_and_combinations():
    assert build_audio_filter(0, 0) is None
    assert build_audio_filter(0, 0, 1.0) is None
    only_volume = build_audio_filter(0, -3.0)
    assert only_volume == "volume=-3.0dB"
    only_pitch = build_audio_filter(2.0, 0)
    assert only_pitch is not None
    assert only_pitch.startswith("rubberband=pitch=")
    assert "tempo=1" in only_pitch and "formant=preserved" in only_pitch
    both = build_audio_filter(1.0, 2.5)
    assert both is not None
    assert both.index("volume=") < both.index("rubberband=")
    # 语速走本地 atempo，可与音量/半音组合，且排在最后
    assert build_audio_filter(0, 0, 1.25) == "atempo=1.25"
    assert build_audio_filter(0, 0, 0.8) == "atempo=0.8"
    combo = build_audio_filter(1.0, 2.5, 0.8)
    assert combo is not None
    assert (
        combo.index("volume=")
        < combo.index("rubberband=")
        < combo.index("atempo=")
    )
    assert combo.endswith("atempo=0.8")


def test_build_audio_filter_rejects_out_of_range():
    with pytest.raises(StudioError):
        build_audio_filter(13, 0)
    with pytest.raises(StudioError):
        build_audio_filter(0, 7)
    with pytest.raises(StudioError):
        build_audio_filter(0, 0, 0.4)
    with pytest.raises(StudioError):
        build_audio_filter(0, 0, 2.1)


def test_wav_duration_and_signature_check(tmp_path):
    path = _write(tmp_path / "a.wav", wav_bytes(seconds=0.25, sample_rate=24000))
    assert wav_duration_ms(path) == 250
    assert is_wav_bytes(wav_bytes())
    assert not is_wav_bytes(b"RIFF1234")
    assert not is_wav_bytes(b"not-a-wav-at-all")


@requires_ffmpeg
def test_post_processing_keeps_duration_and_shifts_pitch(tmp_path):
    source = _write(tmp_path / "in.wav", wav_bytes(seconds=0.6, sample_rate=24000, freq=440.0))
    base_freq = _estimate_freq(source)
    assert base_freq == pytest.approx(440, rel=0.05)

    shifted = str(tmp_path / "shift_up.wav")
    apply_post_processing(source, shifted, pitch_st=2.0, volume_db=0.0)
    assert wav_duration_ms(shifted) == pytest.approx(wav_duration_ms(source), abs=20)
    assert _estimate_freq(shifted) == pytest.approx(base_freq * pitch_ratio(2), rel=0.05)

    shifted_down = str(tmp_path / "shift_down.wav")
    apply_post_processing(source, shifted_down, pitch_st=-4.0, volume_db=0.0)
    assert wav_duration_ms(shifted_down) == pytest.approx(wav_duration_ms(source), abs=20)
    assert _estimate_freq(shifted_down) == pytest.approx(
        base_freq * pitch_ratio(-4), rel=0.05
    )

    with wave.open(shifted, "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (
            1,
            2,
            24000,
        )


@requires_ffmpeg
@requires_ffmpeg
def test_rate_post_processing_changes_duration_and_keeps_pitch(tmp_path):
    source = _write(tmp_path / "in.wav", wav_bytes(seconds=0.6, sample_rate=24000, freq=440.0))
    base_duration = wav_duration_ms(source)
    base_freq = _estimate_freq(source)
    assert base_freq == pytest.approx(440, rel=0.05)

    slow = str(tmp_path / "slow.wav")
    apply_post_processing(source, slow, pitch_st=0, volume_db=0, rate=0.8)
    assert wav_duration_ms(slow) == pytest.approx(base_duration / 0.8, rel=0.03)
    assert _estimate_freq(slow) == pytest.approx(base_freq, rel=0.05)

    fast = str(tmp_path / "fast.wav")
    apply_post_processing(source, fast, pitch_st=0, volume_db=0, rate=1.25)
    assert wav_duration_ms(fast) == pytest.approx(base_duration / 1.25, rel=0.03)
    assert _estimate_freq(fast) == pytest.approx(base_freq, rel=0.05)

    combo = str(tmp_path / "combo.wav")
    apply_post_processing(source, combo, pitch_st=2.0, volume_db=-3.0, rate=1.25)
    assert wav_duration_ms(combo) == pytest.approx(base_duration / 1.25, rel=0.03)
    assert _estimate_freq(combo) == pytest.approx(base_freq * pitch_ratio(2), rel=0.05)
    with wave.open(combo, "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (
            1,
            2,
            24000,
        )


@requires_ffmpeg
def test_volume_post_processing_changes_amplitude(tmp_path):
    source = _write(tmp_path / "in.wav", wav_bytes(seconds=0.3, sample_rate=24000, freq=300.0))
    loud = str(tmp_path / "loud.wav")
    quiet = str(tmp_path / "quiet.wav")
    apply_post_processing(source, loud, pitch_st=0, volume_db=6.0)
    apply_post_processing(source, quiet, pitch_st=0, volume_db=-9.0)

    def peak(path: str) -> int:
        with wave.open(path, "rb") as reader:
            frames = reader.readframes(reader.getnframes())
        return max(abs(v) for v in struct.unpack(f"<{len(frames) // 2}h", frames))

    assert peak(loud) > peak(source) > peak(quiet) > 0


def test_missing_ffmpeg_raises_with_code(tmp_path):
    source = _write(tmp_path / "in.wav", wav_bytes(seconds=0.1, sample_rate=24000))
    with pytest.raises(StudioError) as excinfo:
        apply_post_processing(
            source,
            str(tmp_path / "out.wav"),
            pitch_st=2.0,
            volume_db=0.0,
            ffmpeg_path="definitely-not-an-ffmpeg-exe",
        )
    assert excinfo.value.code == "internal"
    assert "ffmpeg" in excinfo.value.message
