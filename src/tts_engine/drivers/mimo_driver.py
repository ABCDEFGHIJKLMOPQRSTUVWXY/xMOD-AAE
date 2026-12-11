from __future__ import annotations

import base64
import os
import sys
import time

import httpx

from tts_engine.audio_converter import wav_to_mp3
from tts_engine.drivers.base import TTSDriver

_API_URL = "https://api.xiaomimimo.com/v1/chat/completions"
_MODEL_BUILTIN = "mimo-v2.5-tts"
_MODEL_VOICEDESIGN = "mimo-v2.5-tts-voicedesign"

# https://mimo.mi.com/static/docs/quick-start/usage-guide/audio/speech-synthesis-v2.5.md
_MIMO_VOICES = (
    ("mimo_default", None, None),
    ("冰糖", "Female", "zh-CN"),
    ("茉莉", "Female", "zh-CN"),
    ("苏打", "Male", "zh-CN"),
    ("白桦", "Male", "zh-CN"),
    ("Mia", "Female", "en"),
    ("Chloe", "Female", "en"),
    ("Milo", "Male", "en"),
    ("Dean", "Male", "en"),
)


def get_voice_description(voice_params: dict | None) -> str:
    return str((voice_params or {}).get("voice_description") or "").strip()


class MiMoTTSDriver(TTSDriver):
    """Driver for the Xiaomi MiMo TTS API.

    Supports two modes:
    - built-in voice: ``mimo-v2.5-tts`` with a named voice.
    - voicedesign: ``mimo-v2.5-tts-voicedesign`` with a natural-language
      voice description (``voice_params["voice_description"]``).

    The API returns WAV audio which is converted to MP3 via ffmpeg before
    being cached. If ffmpeg is unavailable the WAV is kept (see
    :mod:`tts_engine.audio_converter`).
    """

    id = "mimo"
    display_name = "MiMo TTS"
    output_format = "wav"
    requires_api_key = True

    def get_voices(self) -> list[dict]:
        return [
            {"name": name, "gender": gender, "locale": locale}
            for name, gender, locale in _MIMO_VOICES
        ]

    def get_default_narrator_voice(self) -> str:
        return "Chloe"

    def is_available(self) -> bool:
        if self._get_settings is None:
            return False
        return bool(self._get_settings("mimo_api_key", "").strip())

    def synthesize(
        self,
        text: str,
        voice: str,
        output_path: str,
        voice_params: dict | None = None,
        retries: int = 3,
    ) -> bool:
        if not self.is_available():
            print(
                "[MiMo] API key not configured, cannot synthesize",
                file=sys.stderr,
            )
            return False

        wav_bytes: bytes | None = None
        for attempt in range(retries):
            try:
                wav_bytes = self._request_audio(text, voice, voice_params)
                break
            except Exception as e:
                if attempt < retries - 1:
                    wait = 2 ** attempt
                    print(
                        f"[MiMo] synthesis failed (attempt {attempt + 1}/{retries}): {e}. "
                        f"Retrying in {wait}s...",
                        file=sys.stderr,
                    )
                    time.sleep(wait)
                else:
                    print(
                        f"[MiMo] synthesis failed after {retries} attempts: {e}",
                        file=sys.stderr,
                    )
                    return False

        tmp_wav = output_path + ".tmp.wav"
        try:
            with open(tmp_wav, "wb") as f:
                f.write(wav_bytes)
        except OSError as e:
            print(f"[MiMo] failed to write temp wav: {e}", file=sys.stderr)
            return False

        ffmpeg = ""
        if self._get_settings is not None:
            ffmpeg = self._get_settings("ffmpeg_path", "")

        if wav_to_mp3(tmp_wav, output_path, ffmpeg):
            try:
                os.remove(tmp_wav)
            except OSError:
                pass
            return True

        # ffmpeg 不可用时降级保留 WAV，缓存按实际落地扩展名处理。
        wav_path = os.path.splitext(output_path)[0] + ".wav"
        try:
            os.replace(tmp_wav, wav_path)
            return True
        except OSError as e:
            print(f"[MiMo] failed to keep wav fallback: {e}", file=sys.stderr)
            try:
                os.remove(tmp_wav)
            except OSError:
                pass
            return False

    def _request_audio(
        self,
        text: str,
        voice: str,
        voice_params: dict | None,
    ) -> bytes:
        assert self._get_settings is not None
        api_key = self._get_settings("mimo_api_key", "").strip()
        if not api_key:
            raise RuntimeError("MiMo API key not configured")

        voice_description = get_voice_description(voice_params)
        if voice_description:
            model = _MODEL_VOICEDESIGN
            messages = [
                {"role": "user", "content": voice_description},
                {"role": "assistant", "content": text},
            ]
            # MiMo 会在开启该选项时润色 assistant 文本，朗读需保留原文。
            audio = {"format": "wav", "optimize_text_preview": False}
        else:
            model = _MODEL_BUILTIN
            messages = [
                {"role": "user", "content": "请朗读以下文本"},
                {"role": "assistant", "content": text},
            ]
            audio = {"format": "wav", "voice": voice}

        payload = {"model": model, "messages": messages, "audio": audio}
        resp = httpx.post(
            _API_URL,
            json=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(60.0),
        )
        resp.raise_for_status()
        data = resp.json()

        choices = data.get("choices") or [{}]
        message = choices[0].get("message") or {}
        audio = message.get("audio") or {}
        b64 = audio.get("data") or audio.get("base64") or ""
        if not b64:
            raise RuntimeError("MiMo response missing audio data")
        return base64.b64decode(b64)
