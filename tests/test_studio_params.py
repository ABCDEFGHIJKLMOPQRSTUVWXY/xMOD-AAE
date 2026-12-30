# -*- coding: utf-8 -*-
"""Studio 句级参数：归一化、边界校验、MiMo 文本构造与缓存指纹（S-02）。"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from studio.params import (
    StudioEmotion,
    StudioInlineTag,
    StudioLineParams,
    build_assistant_text,
    build_cache_fingerprint,
    build_style_instruction,
    build_style_tags,
    build_user_content,
    mimo_model_for,
    normalize_params,
    params_from_storage,
    params_to_api,
    params_to_storage,
    validate_params_for_text,
    validate_role_voice,
)


def _role(voice_mode="preset", **extra):
    role = {
        "id": "role-1",
        "voice_mode": voice_mode,
        "voice_id": "冰糖" if voice_mode == "preset" else "",
        "voice_description": "清亮的年轻女声" if voice_mode == "voicedesign" else "",
        "sample_hash": "",
        "sample_path": "",
    }
    role.update(extra)
    return role


# ── 归一化与存储 ────────────────────────────────────────────────
def test_default_params_expand_and_store_empty():
    assert params_to_storage(StudioLineParams()) == {}
    expanded = params_to_api(StudioLineParams())
    assert expanded == {
        "emotion": {"tags": [], "intensity": 1.0, "text": ""},
        "pitchSt": 0.0,
        "rate": 1.0,
        "rateMode": "atempo",
        "volumeDb": 0.0,
        "pauseBeforeMs": 0,
        "pauseAfterMs": 0,
        "inlineTags": [],
    }
    restored = params_from_storage("{}")
    assert restored == StudioLineParams()
    assert params_from_storage("") == StudioLineParams()


def test_rate_mode_default_omitted_and_instruction_stored():
    assert "rateMode" not in params_to_storage(StudioLineParams())
    params = normalize_params({"rate": 0.8, "rateMode": "instruction"})
    assert params_to_storage(params) == {"rate": 0.8, "rateMode": "instruction"}
    assert params_to_api(params)["rateMode"] == "instruction"
    assert params_from_storage(params_to_storage(params)).rateMode == "instruction"


def test_only_non_default_fields_are_stored_and_round_trip():
    params = normalize_params(
        {
            "emotion": {"tags": ["悲伤", "悲伤", " 压低 "], "intensity": 1.26, "text": "低声一点"},
            "pitchSt": 2.13,
            "rate": 1.234,
            "volumeDb": -3.04,
            "pauseBeforeMs": 200,
            "pauseAfterMs": 0,
            "inlineTags": [{"at": 3, "tag": "（叹气）"}, {"at": 1, "tag": "（轻笑）"}],
        }
    )
    stored = params_to_storage(params)
    assert stored["emotion"]["tags"] == ["悲伤", "压低"]
    assert stored["emotion"]["intensity"] == 1.25
    assert stored["pitchSt"] == 2.25  # 2.13 最近 0.25 步长
    assert stored["rate"] == 1.23
    assert stored["volumeDb"] == -3.0
    assert "pauseAfterMs" not in stored  # 默认值不落存储
    assert [item["at"] for item in stored["inlineTags"]] == [1, 3]
    restored = params_from_storage(stored)
    assert restored.emotion.tags == ["悲伤", "压低"]
    assert restored.inlineTags[0].tag == "（轻笑）"


def test_emotion_only_default_subfields_are_omitted():
    params = StudioLineParams(emotion=StudioEmotion(intensity=1.5))
    assert params_to_storage(params) == {"emotion": {"intensity": 1.5}}


def test_inline_tags_are_sorted_by_position():
    params = normalize_params(
        {"inlineTags": [{"at": 5, "tag": "b"}, {"at": 1, "tag": "a"}]}
    )
    assert [tag.tag for tag in params.inlineTags] == ["a", "b"]


# ── 边界校验 ────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "payload",
    [
        {"pitchSt": 12.25},
        {"pitchSt": -13},
        {"rate": 0.49},
        {"rate": 2.01},
        {"rateMode": "unknown"},
        {"volumeDb": 6.1},
        {"volumeDb": -12.1},
        {"pauseBeforeMs": 3001},
        {"pauseAfterMs": -1},
        {"emotion": {"intensity": 2.1}},
        {"emotion": {"tags": ["a", "b", "c", "d"]}},
        {"emotion": {"tags": ["x" * 17]}},
        {"emotion": {"text": "长" * 121}},
        {"emotion": {"tags": ["含\n换行"]}},
        {"emotion": {"text": "含\n换行"}},
        {"inlineTags": [{"at": -1, "tag": "x"}]},
        {"inlineTags": [{"at": 0, "tag": ""}]},
        {"inlineTags": [{"at": 0, "tag": "x" * 25}]},
        {"inlineTags": [{"at": 0, "tag": "坏\n标签"}]},
        {"inlineTags": [{"at": 0, "tag": "x"}] * 21},
        {"unknownField": 1},
    ],
)
def test_out_of_range_or_unknown_fields_are_rejected(payload):
    with pytest.raises(ValidationError):
        StudioLineParams.model_validate(payload)


def test_inline_tag_must_fit_text_length():
    params = StudioLineParams(inlineTags=[StudioInlineTag(at=5, tag="（叹气）")])
    validate_params_for_text("正好五个字符。", params)  # len = 8 >= 5
    with pytest.raises(ValueError):
        validate_params_for_text("短", params)


def test_finite_number_guard():
    with pytest.raises(ValidationError):
        StudioLineParams.model_validate({"pitchSt": float("nan")})


# ── MiMo 文本构造 ────────────────────────────────────────────────
def test_style_instruction_neutral_is_empty():
    assert build_style_instruction(StudioLineParams()) == ""


def test_style_instruction_covers_tags_guide_intensity_but_not_rate():
    params = normalize_params(
        {
            "emotion": {"tags": ["悲伤", "压低"], "intensity": 1.0, "text": ""},
        }
    )
    assert build_style_instruction(params) == "用悲伤、压低的语气说话。"
    params = normalize_params(
        {
            "emotion": {"tags": [], "intensity": 1.6, "text": "低声一点。"},
            "rate": 1.25,
        }
    )
    instruction = build_style_instruction(params)
    assert instruction == "低声一点，用自然的语气说话，情绪强度非常强烈。"
    assert "语速" not in instruction
    slow = build_style_instruction(
        normalize_params({"rate": 0.8, "emotion": {"tags": ["平静"]}})
    )
    assert slow == "用平静的语气说话。"
    # atempo 模式（默认）下只改语速不产生 MiMo 指令（由本地后处理实现）
    assert build_style_instruction(normalize_params({"rate": 0.8})) == ""
    # instruction 模式把语速写回 MiMo 指令
    fast = build_style_instruction(
        normalize_params({"rate": 1.25, "rateMode": "instruction"})
    )
    assert fast == "用自然的语气说话，语速比平时快25%。"
    slow_tagged = build_style_instruction(
        normalize_params(
            {"rate": 0.8, "rateMode": "instruction", "emotion": {"tags": ["平静"]}}
        )
    )
    assert slow_tagged == "用平静的语气说话，语速比平时慢20%。"
    # rate=1.0 时 instruction 模式不产生多余指令
    assert build_style_instruction(
        normalize_params({"rate": 1.0, "rateMode": "instruction"})
    ) == ""


def test_style_tags_and_assistant_text():
    params = normalize_params(
        {
            "emotion": {"tags": ["悲伤", "压低"]},
            "inlineTags": [{"at": 2, "tag": "（叹气）"}],
        }
    )
    assert build_style_tags(params) == ["悲伤", "压低"]
    assert build_assistant_text("你好吗？", params) == "(悲伤 压低)你好（叹气）吗？"
    assert build_assistant_text("你好吗？", StudioLineParams()) == "你好吗？"


def test_assistant_text_clamps_inline_tag_position():
    params = normalize_params(
        {"inlineTags": [{"at": 99, "tag": "（轻笑）"}, {"at": 0, "tag": "（低语）"}]}
    )
    assert build_assistant_text("你好", params) == "（低语）你好（轻笑）"


def test_user_content_by_voice_mode():
    params = normalize_params({"emotion": {"tags": ["悲伤"]}})
    assert build_user_content(_role("preset"), params) == "用悲伤的语气说话。"
    assert build_user_content(_role("voicedesign"), params) == "清亮的年轻女声"
    assert build_user_content(_role("voiceclone"), params) == "用悲伤的语气说话。"


def test_mimo_model_mapping():
    assert mimo_model_for("preset") == "mimo-v2.5-tts"
    assert mimo_model_for("voicedesign") == "mimo-v2.5-tts-voicedesign"
    assert mimo_model_for("voiceclone") == "mimo-v2.5-tts-voiceclone"


# ── 缓存指纹 ────────────────────────────────────────────────────
def test_fingerprint_stable_and_sensitive_to_effective_fields():
    role = _role()
    params = normalize_params({"emotion": {"tags": ["悲伤"]}, "pitchSt": 2.0})
    assistant = build_assistant_text("你好。", params)
    fp1 = build_cache_fingerprint(role, params, assistant)
    fp2 = build_cache_fingerprint(role, params, assistant)
    assert fp1 == fp2
    assert "voice_description" not in fp1 and "sample_path" not in fp1

    changed_pitch = normalize_params({"emotion": {"tags": ["悲伤"]}, "pitchSt": 2.5})
    assert build_cache_fingerprint(
        role, changed_pitch, build_assistant_text("你好。", changed_pitch)
    ) != fp1

    changed_tag = normalize_params({"emotion": {"tags": ["开心"]}, "pitchSt": 2.0})
    assert build_cache_fingerprint(
        role, changed_tag, build_assistant_text("你好。", changed_tag)
    ) != fp1

    changed_rate = normalize_params(
        {"emotion": {"tags": ["悲伤"]}, "pitchSt": 2.0, "rate": 0.8}
    )
    fp_rate = build_cache_fingerprint(
        role, changed_rate, build_assistant_text("你好。", changed_rate)
    )
    assert fp_rate != fp1 and fp_rate["rate"] == 0.8
    assert fp_rate["rateMode"] == "atempo"
    assert "语速" not in fp_rate["user"]

    instruction = normalize_params(
        {
            "emotion": {"tags": ["悲伤"]},
            "pitchSt": 2.0,
            "rate": 0.8,
            "rateMode": "instruction",
        }
    )
    fp_instruction = build_cache_fingerprint(
        role, instruction, build_assistant_text("你好。", instruction)
    )
    assert fp_instruction != fp_rate
    assert fp_instruction["rateMode"] == "instruction"
    assert "语速比平时慢20%" in fp_instruction["user"]


def test_rate_mode_only_matters_when_rate_is_not_default():
    role = _role()
    atempo = normalize_params({"rate": 1.0, "rateMode": "atempo"})
    instruction = normalize_params({"rate": 1.0, "rateMode": "instruction"})
    assert build_cache_fingerprint(
        role, atempo, build_assistant_text("你好。", atempo)
    ) == build_cache_fingerprint(
        role, instruction, build_assistant_text("你好。", instruction)
    )
    slow_atempo = normalize_params({"rate": 0.8, "rateMode": "atempo"})
    slow_instr = normalize_params({"rate": 0.8, "rateMode": "instruction"})
    assert build_cache_fingerprint(
        role, slow_atempo, build_assistant_text("你好。", slow_atempo)
    ) != build_cache_fingerprint(
        role, slow_instr, build_assistant_text("你好。", slow_instr)
    )


def test_fingerprint_uses_sample_hash_for_voiceclone():
    role = _role("voiceclone", sample_hash="abc123")
    params = StudioLineParams()
    assistant = build_assistant_text("你好。", params)
    fp = build_cache_fingerprint(role, params, assistant)
    assert fp["model"] == "mimo-v2.5-tts-voiceclone"
    assert fp["sampleHash"] == "abc123"
    other_path = dict(role, sample_path="voices/other.wav")
    assert build_cache_fingerprint(other_path, params, assistant) == fp
    other_hash = dict(role, sample_hash="def456")
    assert build_cache_fingerprint(other_hash, params, assistant) != fp


def test_voicedesign_fingerprint_ignores_instruction_only_params():
    role = _role("voicedesign")
    base = StudioLineParams()
    assistant = build_assistant_text("你好。", base)
    fp_base = build_cache_fingerprint(role, base, assistant)
    assert fp_base["rate"] == 1.0
    # voicedesign 的 user 固定为音色描述：强度/指导不会发送，指纹不应变化
    varied = normalize_params({"emotion": {"intensity": 1.8, "text": "更慢"}})
    assert build_cache_fingerprint(
        role, varied, build_assistant_text("你好。", varied)
    ) == fp_base
    # 语速经本地 atempo 对 voicedesign 生效 → 指纹变化
    slower = normalize_params({"rate": 0.7})
    fp_slower = build_cache_fingerprint(
        role, slower, build_assistant_text("你好。", slower)
    )
    assert fp_slower != fp_base
    # voicedesign 无法发送语速指令：instruction 模式实际按 atempo → 指纹与 atempo 相同
    slower_instruction = normalize_params({"rate": 0.7, "rateMode": "instruction"})
    fp_fallback = build_cache_fingerprint(
        role, slower_instruction, build_assistant_text("你好。", slower_instruction)
    )
    assert fp_fallback == fp_slower
    assert fp_fallback["rateMode"] == "atempo"
    assert fp_fallback["user"] == "清亮的年轻女声"
    # 标签会进入 assistant 前缀 → 指纹变化
    tagged = normalize_params({"emotion": {"tags": ["悲伤"]}})
    assert build_cache_fingerprint(
        role, tagged, build_assistant_text("你好。", tagged)
    ) != fp_base


# ── 音色绑定校验 ────────────────────────────────────────────────
def test_role_voice_validation():
    validate_role_voice("preset", "冰糖", "")
    validate_role_voice("voicedesign", "", "描述")
    validate_role_voice("voiceclone", "sample-id", "")
    for mode, voice_id, description in (
        ("unknown", "x", ""),
        ("preset", "", ""),
        ("voicedesign", "", ""),
        ("voiceclone", "", ""),
    ):
        with pytest.raises(ValueError):
            validate_role_voice(mode, voice_id, description)
