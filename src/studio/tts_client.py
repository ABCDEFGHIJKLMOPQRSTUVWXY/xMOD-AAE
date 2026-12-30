# -*- coding: utf-8 -*-
"""MiMo Studio TTS 客户端（非流式 WAV）。

与阅读器用的 ``tts_engine.drivers.mimo_driver`` 分开：Studio 需要逐句构造
user（表演指令/音色描述）与 assistant（``(风格)文本`` + 行内标签），并让
调用方完整控制落盘与后处理，不把句级参数塞进阅读器缓存语义。

请求形状依据 MiMo 官方文档（mimo-v2.5-tts / -voicedesign / -voiceclone）：
- 目标文本必须放 ``role=assistant`` 的 content；
- ``role=user`` 放自然语言指令；voicedesign 模式必填=音色描述；
- ``audio.voice``：preset 为音色名；voiceclone 为 ``data:audio/wav;base64,...``
  （样本 mp3/wav，base64 后 ≤ 10MB）；
- voicedesign 传 ``optimize_text_preview: false``（禁止润色用户文本）。
"""
from __future__ import annotations

import base64
import time
from typing import Any, Callable

import httpx

from studio.errors import StudioError, StudioProviderError
from studio.params import MIMO_MODEL_VOICEDESIGN

DEFAULT_MIMO_URL = "https://api.xiaomimimo.com/v1/chat/completions"
#: voiceclone 样本 base64 后上限 10MB；原始字节按 3/4 折算再留余量。
SAMPLE_MAX_BASE64_BYTES = 10 * 1024 * 1024
SAMPLE_MAX_BYTES = 7_400_000

_RESPONSE_PREVIEW_CHARS = 200


def _preview(text: str) -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned[:_RESPONSE_PREVIEW_CHARS]


def build_payload(
    *,
    model: str,
    user_content: str,
    assistant_content: str,
    audio_voice: str | None = None,
) -> dict[str, Any]:
    """构造 MiMo chat/completions 请求体（纯函数，便于单测）。"""
    is_design = model == MIMO_MODEL_VOICEDESIGN
    messages: list[dict[str, str]] = []
    if user_content or is_design:
        messages.append({"role": "user", "content": user_content})
    messages.append({"role": "assistant", "content": assistant_content})
    audio: dict[str, Any] = {"format": "wav"}
    if is_design:
        audio["optimize_text_preview"] = False
    else:
        audio["voice"] = audio_voice or ""
    return {"model": model, "messages": messages, "audio": audio}


class MiMoStudioClient:
    """同步 MiMo TTS 调用：3 次重试（429/5xx/超时/连接）、非流式、返回 WAV 字节。"""

    def __init__(
        self,
        api_key_getter: Callable[[], str] | str,
        *,
        url: str = DEFAULT_MIMO_URL,
        timeout_sec: float = 90.0,
        max_retries: int = 3,
        backoff_sec: float = 1.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key_getter if callable(api_key_getter) else (lambda: str(api_key_getter))
        self.url = url
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec
        self._transport = transport
        self._sleep = sleep

    def api_key(self) -> str:
        return (self._api_key() or "").strip()

    def synthesize(
        self,
        *,
        model: str,
        user_content: str,
        assistant_content: str,
        audio_voice: str | None = None,
    ) -> bytes:
        api_key = self.api_key()
        if not api_key:
            raise StudioProviderError("未配置 MiMo API key（设置页填写 mimo_api_key）")
        payload = build_payload(
            model=model,
            user_content=user_content,
            assistant_content=assistant_content,
            audio_voice=audio_voice,
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        last_error: StudioProviderError | None = None
        with httpx.Client(timeout=self.timeout_sec, transport=self._transport) as client:
            for attempt in range(self.max_retries + 1):
                retryable = False
                try:
                    response = client.post(self.url, json=payload, headers=headers)
                except httpx.TimeoutException as exc:
                    last_error = StudioProviderError(
                        f"MiMo 请求超时（{self.timeout_sec:.0f}s）",
                        code="provider_timeout",
                    )
                    retryable = True
                    _ = exc
                except httpx.HTTPError as exc:
                    last_error = StudioProviderError(
                        f"MiMo 请求失败：{type(exc).__name__}"
                    )
                    retryable = True
                else:
                    status = response.status_code
                    if status == 429 or status >= 500:
                        last_error = StudioProviderError(
                            f"MiMo 返回 HTTP {status}：{_preview(response.text)}"
                        )
                        retryable = True
                    elif status >= 400:
                        raise StudioProviderError(
                            f"MiMo 返回 HTTP {status}：{_preview(response.text)}"
                        )
                    else:
                        return self._parse_audio(response)
                if retryable and attempt < self.max_retries:
                    self._sleep(self.backoff_sec * (2**attempt))
        raise last_error or StudioProviderError("MiMo 请求失败")

    def _parse_audio(self, response: httpx.Response) -> bytes:
        try:
            data = response.json()
        except ValueError as exc:
            raise StudioProviderError("MiMo 响应不是合法 JSON") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        message: dict[str, Any] = {}
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
        audio = message.get("audio") if isinstance(message, dict) else None
        b64 = ""
        if isinstance(audio, dict):
            b64 = audio.get("data") or audio.get("base64") or ""
        if not b64:
            raise StudioProviderError("MiMo 响应缺少音频数据")
        try:
            raw = base64.b64decode(b64)
        except Exception as exc:  # noqa: BLE001 - base64 非法统一报错
            raise StudioProviderError("MiMo 音频 base64 解码失败") from exc
        if not raw:
            raise StudioProviderError("MiMo 返回空音频")
        return raw


def audio_data_uri(raw: bytes, mime: str = "audio/wav") -> str:
    """音色样本 → ``data:<mime>;base64,<...>``（超限先报错，避免白发请求）。"""
    if not raw:
        raise StudioError("音色样本为空")
    encoded = base64.b64encode(raw).decode("ascii")
    if len(encoded) > SAMPLE_MAX_BASE64_BYTES:
        raise StudioError("音色样本过大：base64 编码后超过 10MB 上限")
    return f"data:{mime};base64,{encoded}"
