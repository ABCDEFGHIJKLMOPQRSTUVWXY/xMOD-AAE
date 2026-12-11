# -*- coding: utf-8 -*-
"""驱动与音色注册表覆盖（此前 edge_tts_driver / mimo_driver / voice_registry
全部零测试引用）。全部为纯逻辑断言，不发网络请求。"""
import base64

import httpx
import pytest

from tts_engine import voice_registry
from tts_engine.drivers import create_driver_manager
from tts_engine.drivers.edge_tts_driver import EdgeTTSDriver
from tts_engine.drivers.mimo_driver import MiMoTTSDriver


# ── Edge TTS 音色注册表 ──────────────────────────────────────────
def test_registry_voices_are_chinese_and_well_formed():
    voices = voice_registry.get_voices()
    assert len(voices) >= 20, "内置中文音色应有 20 个以上"
    for voice in voices:
        assert voice["name"], "音色必须有 name"
        assert voice["locale"].startswith("zh-"), voice
        assert voice["gender"] in {"Male", "Female"}
        assert voice["age_group"]


def test_registry_get_voices_returns_copy():
    """返回副本：调用方修改不得污染注册表（回归防串改）。"""
    first = voice_registry.get_voices()
    first.append({"name": "注入的假音色"})
    second = voice_registry.get_voices()
    assert not any(v["name"] == "注入的假音色" for v in second)


def test_registry_default_narrator_and_lookup():
    default = voice_registry.get_default_narrator_voice()
    assert default == "zh-CN-XiaoxiaoNeural"
    assert voice_registry.get_voice_by_name(default)["name"] == default
    assert voice_registry.get_voice_by_name("不存在的音色") is None


# ── Edge TTS 驱动 ────────────────────────────────────────────────
def test_edge_driver_metadata_and_voices():
    driver = EdgeTTSDriver()
    assert driver.id == "edge-tts"
    assert driver.output_format == "mp3"
    assert driver.requires_api_key is False
    assert driver.is_available() is True
    names = {v["name"] for v in driver.get_voices()}
    assert "zh-CN-XiaoxiaoNeural" in names
    assert driver.get_default_narrator_voice() == "zh-CN-XiaoxiaoNeural"


# ── MiMo 驱动 ────────────────────────────────────────────────────
def test_mimo_requires_api_key_to_be_available():
    """is_available 依密钥存在与否：无密钥一律不可用（避免合成期才报错）。"""
    assert MiMoTTSDriver(get_settings=lambda k, d="": "").is_available() is False
    assert MiMoTTSDriver(get_settings=None).is_available() is False
    assert (
        MiMoTTSDriver(get_settings=lambda k, d="": "  sk-x  ").is_available()
        is True
    ), "密钥应 strip 后判断，纯空白不算已配置"


def test_mimo_metadata_and_default_voice():
    driver = MiMoTTSDriver(get_settings=lambda k, d="": "sk-x")
    assert driver.id == "mimo"
    assert driver.output_format == "wav"
    assert driver.requires_api_key is True
    assert driver.get_default_narrator_voice() == "Chloe"
    voices = driver.get_voices()
    assert any(v["name"] == "Chloe" for v in voices)
    assert {v["name"] for v in voices if v["locale"] == "zh-CN"} == {
        "冰糖", "茉莉", "苏打", "白桦",
    }


@pytest.mark.parametrize(
    ("params", "model", "user_message", "audio"),
    [
        (
            {"voice_description": "  年轻男声，自然轻声。  "},
            "mimo-v2.5-tts-voicedesign",
            "年轻男声，自然轻声。",
            {"format": "wav", "optimize_text_preview": False},
        ),
        (
            {"voice_description": "  "},
            "mimo-v2.5-tts",
            "请朗读以下文本",
            {"format": "wav", "voice": "Chloe"},
        ),
    ],
)
def test_mimo_sends_original_text_separately_from_voice_description(
    monkeypatch, params, model, user_message, audio
):
    driver = MiMoTTSDriver(get_settings=lambda key, default="": "sk-x")
    spoken = "  『这句不润色。』她笑了。\n下一行。  "

    def post(url, *, json, headers, timeout):
        assert json == {
            "model": model,
            "messages": [
                {"role": "user", "content": user_message},
                {"role": "assistant", "content": spoken},
            ],
            "audio": audio,
        }
        encoded = base64.b64encode(b"test audio").decode()
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"audio": {"data": encoded}}}]},
        )

    monkeypatch.setattr(httpx, "post", post)
    assert driver._request_audio(spoken, "Chloe", params) == b"test audio"


# ── 工厂与注册表接通 ─────────────────────────────────────────────
def test_create_driver_manager_registers_both_builtin_drivers():
    settings: dict[str, str] = {}

    manager = create_driver_manager(
        get_settings=lambda k, d="": settings.get(k, d),
        set_settings=lambda k, v: settings.__setitem__(k, v),
    )
    ids = {d.id for d in manager.list_drivers()}
    assert ids == {"edge-tts", "mimo"}
    assert manager.get_current_driver().id == "edge-tts"
    assert manager.get_driver("edge-tts") is not None
    assert manager.get_driver("mimo") is not None
    assert manager.get_driver("不存在") is None


def test_driver_switch_persists_and_rejects_unknown():
    settings: dict[str, str] = {"tts_driver": "edge-tts"}
    manager = create_driver_manager(
        get_settings=lambda k, d="": settings.get(k, d),
        set_settings=lambda k, v: settings.__setitem__(k, v),
    )
    assert manager.set_current_driver("mimo") is True
    assert settings["tts_driver"] == "mimo"
    assert manager.get_current_driver().id == "mimo"
    assert manager.set_current_driver("不存在") is False
    assert manager.get_current_driver().id == "mimo", "拒绝非法切换后不应改变当前驱动"
