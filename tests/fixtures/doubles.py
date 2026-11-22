# -*- coding: utf-8 -*-
"""确定性测试替身：假 LLM、假 TTS 驱动、内存 keyring、WAV 构造。

这些替身不发起任何网络请求，行为由调用方参数完全决定（延迟、失败、取消），
供 P0-02 及后续任务在没有真实模型/引擎/凭据时复现完整流程。
"""
from __future__ import annotations

import io
import json
import math
import struct
import threading
import time
import wave

from tts_engine.drivers.base import TTSDriver

DEFAULT_SAMPLE_RATE = 16000


class FakeCancelled(RuntimeError):
    """替身在取消信号已置位时抛出的异常。"""


class FakeTTSFailure(RuntimeError):
    """替身模拟引擎异常（区别于返回 False 的软失败）。"""


def wav_bytes(
    seconds: float = 0.2,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    freq: float = 440.0,
) -> bytes:
    """生成可播放的 16-bit 单声道 PCM WAV 字节。"""
    frames = max(1, int(seconds * sample_rate))
    data = bytearray()
    for index in range(frames):
        value = int(0.3 * 32767 * math.sin(2 * math.pi * freq * index / sample_rate))
        data += struct.pack("<h", value)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(bytes(data))
    return buffer.getvalue()


class FakeKeyring:
    """内存 keyring：记录调用，永不触碰系统凭据库。"""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[str, str, str]] = []

    def get_password(self, service: str, key: str) -> str | None:
        self.calls.append(("get", service, key))
        return self.store.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self.calls.append(("set", service, key))
        self.store[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self.calls.append(("delete", service, key))
        self.store.pop((service, key), None)


class FakeLLM:
    """按队列返回固定内容的 LLM 替身，可注入延迟、错误与取消。

    ``responses`` 为空时返回一份空分析结果 JSON，保证解析路径可用。
    """

    def __init__(
        self,
        responses: list[str] | None = None,
        delay: float = 0.0,
        error: Exception | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.requests: list[dict] = []
        self.delay = delay
        self.error = error
        self.cancel_event = cancel_event

    def __len__(self) -> int:
        return len(self.requests)

    def call(self, prompt: str, *args, **kwargs) -> str:
        self.requests.append({"prompt": prompt, "args": args, "kwargs": kwargs})
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise FakeCancelled("LLM 调用已取消")
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        if self.responses:
            return self.responses.pop(0)
        return json.dumps({"characters": [], "scenes": [], "attributions": []}, ensure_ascii=False)

    def install(self, monkeypatch, analyzer_cls=None) -> "FakeLLM":
        """把 ``LLMCharacterAnalyzer._call_llm`` 换成该替身（返回 self 便于链式断言）。"""
        from character_engine.llm_analyzer import LLMCharacterAnalyzer

        target = analyzer_cls or LLMCharacterAnalyzer

        def _call(self_inner, prompt, *args, **kwargs):
            return self.call(prompt, *args, **kwargs)

        monkeypatch.setattr(target, "_call_llm", _call)
        return self


class FakeTTSDriver(TTSDriver):
    """写真实可播放 WAV 的 TTS 替身，失败与取消可配置。

    与内置驱动保持一致：软失败返回 ``False``；``raise_on_error`` 打开时抛
    :class:`FakeTTSFailure` 以覆盖异常路径。
    """

    id = "fake-tts"
    display_name = "假 TTS"
    output_format = "wav"
    requires_api_key = False

    def __init__(
        self,
        seconds: float = 0.2,
        delay: float = 0.0,
        fail_times: int = 0,
        fail_forever: bool = False,
        raise_on_error: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> None:
        super().__init__()
        self.calls: list[dict] = []
        self.seconds = seconds
        self.delay = delay
        self.fail_times = fail_times
        self.fail_forever = fail_forever
        self.raise_on_error = raise_on_error
        self.cancel_event = cancel_event

    def get_voices(self) -> list[dict]:
        return [
            {
                "name": "fake-voice",
                "gender": "neutral",
                "locale": "zh-CN",
                "age_group": "adult",
                "description": "确定性测试音色",
            }
        ]

    def get_default_narrator_voice(self) -> str:
        return "fake-voice"

    def is_available(self) -> bool:
        return True

    def synthesize(
        self,
        text: str,
        voice: str,
        output_path: str,
        voice_params: dict | None = None,
        retries: int = 3,
    ) -> bool:
        self.calls.append(
            {
                "text": text,
                "voice": voice,
                "output_path": output_path,
                "voice_params": voice_params,
            }
        )
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise FakeCancelled("TTS 合成已取消")
        if self.delay:
            time.sleep(self.delay)
        if self.fail_forever or self.fail_times > 0:
            if self.fail_times > 0:
                self.fail_times -= 1
            if self.raise_on_error:
                raise FakeTTSFailure("合成失败（测试替身）")
            return False
        with open(output_path, "wb") as handle:
            handle.write(wav_bytes(self.seconds))
        return True
