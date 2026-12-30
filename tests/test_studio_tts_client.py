# -*- coding: utf-8 -*-
"""MiMo Studio 客户端（S-04）：请求构造、响应解析、重试与错误（不触网）。"""
from __future__ import annotations

import base64
import json

import httpx
import pytest

from studio.errors import StudioError, StudioProviderError
from studio.params import (
    MIMO_MODEL_PRESET,
    MIMO_MODEL_VOICECLONE,
    MIMO_MODEL_VOICEDESIGN,
)
from studio.tts_client import MiMoStudioClient, audio_data_uri, build_payload
from tests.fixtures.doubles import wav_bytes

_WAV = wav_bytes(seconds=0.05, sample_rate=24000)


def _ok_response(payload: dict | None = None) -> httpx.Response:
    audio = base64.b64encode(_WAV).decode("ascii")
    body = payload or {
        "choices": [{"message": {"audio": {"data": audio}}}],
    }
    return httpx.Response(200, json=body)


# ── 请求体构造 ──────────────────────────────────────────────────
def test_payload_preset_without_user_omits_user_message():
    payload = build_payload(
        model=MIMO_MODEL_PRESET,
        user_content="",
        assistant_content="你好。",
        audio_voice="冰糖",
    )
    assert payload == {
        "model": "mimo-v2.5-tts",
        "messages": [{"role": "assistant", "content": "你好。"}],
        "audio": {"format": "wav", "voice": "冰糖"},
    }


def test_payload_preset_with_user_instruction():
    payload = build_payload(
        model=MIMO_MODEL_PRESET,
        user_content="用悲伤的语气说话。",
        assistant_content="(悲伤)你好。",
        audio_voice="冰糖",
    )
    assert payload["messages"] == [
        {"role": "user", "content": "用悲伤的语气说话。"},
        {"role": "assistant", "content": "(悲伤)你好。"},
    ]
    assert payload["audio"] == {"format": "wav", "voice": "冰糖"}


def test_payload_voicedesign_always_has_user_and_no_voice():
    payload = build_payload(
        model=MIMO_MODEL_VOICEDESIGN,
        user_content="清亮的年轻女声",
        assistant_content="(悲伤)你好。",
    )
    assert payload["messages"][0] == {"role": "user", "content": "清亮的年轻女声"}
    assert payload["audio"] == {"format": "wav", "optimize_text_preview": False}


def test_payload_voiceclone_passes_data_uri_as_voice():
    uri = audio_data_uri(_WAV, "audio/wav")
    payload = build_payload(
        model=MIMO_MODEL_VOICECLONE,
        user_content="",
        assistant_content="你好。",
        audio_voice=uri,
    )
    assert payload["messages"] == [{"role": "assistant", "content": "你好。"}]
    assert payload["audio"] == {"format": "wav", "voice": uri}
    assert uri.startswith("data:audio/wav;base64,")


# ── 合成请求与重试 ──────────────────────────────────────────────
def test_synthesize_success_sends_expected_request_and_returns_wav():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _ok_response()

    client = MiMoStudioClient(
        "test-key", transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )
    raw = client.synthesize(
        model=MIMO_MODEL_PRESET,
        user_content="用开心的语气说话。",
        assistant_content="(开心)你好。",
        audio_voice="冰糖",
    )
    assert raw == _WAV
    assert len(seen) == 1
    request = seen[0]
    assert request.url == "https://api.xiaomimimo.com/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-key"
    body = json.loads(request.content.decode("utf-8"))
    assert body["model"] == "mimo-v2.5-tts"
    assert body["audio"]["format"] == "wav"


def test_synthesize_retries_on_500_then_succeeds():
    calls = []
    sleeps = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(502, text="bad gateway")
        return _ok_response()

    client = MiMoStudioClient(
        "k",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        backoff_sec=0.5,
    )
    raw = client.synthesize(
        model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
    )
    assert raw == _WAV
    assert len(calls) == 3
    assert sleeps == [0.5, 1.0]


def test_synthesize_retries_on_429_then_gives_provider_error():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429, text="rate limited")

    client = MiMoStudioClient(
        "k", transport=httpx.MockTransport(handler), sleep=lambda _s: None, max_retries=2
    )
    with pytest.raises(StudioProviderError) as excinfo:
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    assert len(calls) == 3
    assert excinfo.value.code == "provider_unavailable"
    assert "429" in excinfo.value.message


def test_synthesize_400_is_not_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, text="bad request body")

    client = MiMoStudioClient(
        "k", transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )
    with pytest.raises(StudioProviderError) as excinfo:
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    assert len(calls) == 1
    assert excinfo.value.code == "provider_unavailable"


def test_synthesize_timeout_retries_and_reports_provider_timeout():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timeout")

    client = MiMoStudioClient(
        "k",
        transport=httpx.MockTransport(handler),
        sleep=lambda _s: None,
        max_retries=1,
        timeout_sec=5,
    )
    with pytest.raises(StudioProviderError) as excinfo:
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    assert len(calls) == 2
    assert excinfo.value.code == "provider_timeout"


def test_synthesize_missing_audio_payload_is_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {}}]})

    client = MiMoStudioClient("k", transport=httpx.MockTransport(handler))
    with pytest.raises(StudioProviderError) as excinfo:
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    assert "音频" in excinfo.value.message


def test_synthesize_without_api_key_does_not_call_network():
    called = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        called.append(request)
        return _ok_response()

    client = MiMoStudioClient("", transport=httpx.MockTransport(handler))
    with pytest.raises(StudioProviderError) as excinfo:
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    assert "API key" in excinfo.value.message
    assert called == []


def test_api_key_getter_is_read_per_call():
    keys = ["", "later-key"]
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return _ok_response()

    client = MiMoStudioClient(
        lambda: keys.pop(0), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(StudioProviderError):
        client.synthesize(
            model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。"
        )
    client.synthesize(model=MIMO_MODEL_PRESET, user_content="", assistant_content="你好。")
    assert seen == ["Bearer later-key"]


# ── 样本 data URI ───────────────────────────────────────────────
def test_audio_data_uri_encodes_and_rejects_oversize():
    uri = audio_data_uri(b"abc", "audio/mpeg")
    assert uri == "data:audio/mpeg;base64,YWJj"
    with pytest.raises(StudioError):
        audio_data_uri(b"x" * 8_000_000)
    with pytest.raises(StudioError):
        audio_data_uri(b"")
