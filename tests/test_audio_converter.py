# -*- coding: utf-8 -*-
import os
import shutil
import sys
import wave

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tts_engine.audio_converter import wav_to_mp3


def _write_silent_wav(path: str, seconds: float = 0.1) -> None:
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        frames = b"\x00\x00" * int(16000 * seconds)
        f.writeframes(frames)


def test_wav_to_mp3_missing_ffmpeg(tmp_path):
    wav = str(tmp_path / "in.wav")
    mp3 = str(tmp_path / "out.mp3")
    _write_silent_wav(wav)
    assert wav_to_mp3(wav, mp3, "ffmpeg-definitely-not-installed-xyz") is False
    assert not os.path.exists(mp3)


def test_wav_to_mp3_empty_ffmpeg_path_tries_path(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available on this machine")
    wav = str(tmp_path / "in.wav")
    mp3 = str(tmp_path / "out.mp3")
    _write_silent_wav(wav)
    assert wav_to_mp3(wav, mp3, "") is True
    assert os.path.exists(mp3)
    assert os.path.getsize(mp3) > 0


def test_wav_to_mp3_converts_when_ffmpeg_available(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available on this machine")
    wav = str(tmp_path / "in.wav")
    mp3 = str(tmp_path / "out.mp3")
    _write_silent_wav(wav)
    assert wav_to_mp3(wav, mp3, shutil.which("ffmpeg")) is True
    assert os.path.exists(mp3)
    assert os.path.getsize(mp3) > 0


def test_wav_to_mp3_accepts_atomic_temp_output_name(tmp_path):
    """输出名是原子发布临时名（无 .mp3 后缀）时也必须成功。

    回归：MiMo 驱动把 mp3 写到 ``<key>.mp3.<token>.tmp``，ffmpeg 无法从扩展名
    推断封装格式，于是每次合成都失败并静默降级留 WAV（2026-11-26 实际事故）。
    """
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available on this machine")
    wav = str(tmp_path / "in.wav")
    out = str(tmp_path / "deadbeef.mp3.1a2b3c4d.tmp")
    _write_silent_wav(wav)
    assert wav_to_mp3(wav, out, "") is True
    assert os.path.exists(out)
    assert os.path.getsize(out) > 0
