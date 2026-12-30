# -*- coding: utf-8 -*-
"""句级参数模型：归一化、MiMo 文本构造与缓存指纹。

这里的模型同时是跨端契约的唯一事实来源：``server.contracts.models_studio``
直接复用这些 pydantic 模型，因此字段名就是线上字段名（camelCase）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: 与设计文档一致的边界（服务端严格校验；UI 可更窄）。
TAG_MAX = 3
TAG_MAX_LEN = 16
GUIDE_MAX_LEN = 120
INTENSITY_RANGE = (0.0, 2.0)
PITCH_RANGE = (-12.0, 12.0)
RATE_RANGE = (0.5, 2.0)
VOLUME_RANGE = (-12.0, 6.0)
PAUSE_MAX_MS = 3000
INLINE_TAG_MAX = 20
INLINE_TAG_LEN = 24
LINE_TEXT_MAX_LEN = 200

#: 渲染/请求口径版本：算法或拼接规则变化时递增（进缓存键）。
STUDIO_REV = 1
POST_REV = 1

#: MiMo 模型 ID（官方文档 mimo-v2.5-tts 系列，2026-10、12 两次核对仍在列）。
MIMO_MODEL_PRESET = "mimo-v2.5-tts"
MIMO_MODEL_VOICEDESIGN = "mimo-v2.5-tts-voicedesign"
MIMO_MODEL_VOICECLONE = "mimo-v2.5-tts-voiceclone"

VOICE_MODES = ("preset", "voicedesign", "voiceclone")
#: 语速实现方式：atempo=本地后处理（默认，时长精确）；instruction=MiMo 指令（更自然、时长有偏差）。
#: voicedesign 的 user 固定为音色描述，无法发送指令 → 始终按 atempo 生效。
RATE_MODES = ("atempo", "instruction")
RateMode = Literal["atempo", "instruction"]

#: MiMo 官方文档推荐风格标签里与情绪相关的一组（前端 chip 用）。
EMOTION_TAG_GROUPS: list[tuple[str, list[str]]] = [
    ("基础情绪", ["开心", "悲伤", "愤怒", "恐惧", "惊讶", "兴奋", "委屈", "平静", "冷漠"]),
    ("复合情绪", ["怅然", "欣慰", "无奈", "愧疚", "释然", "嫉妒", "厌倦", "忐忑", "动情"]),
    ("语调气质", ["温柔", "高冷", "活泼", "严肃", "慵懒", "俏皮", "深沉", "干练", "凌厉"]),
]

_LINE_BREAK_RE = re.compile(r"[\r\n]+")


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _no_newline(value: str, field: str) -> str:
    if _LINE_BREAK_RE.search(value):
        raise ValueError(f"{field} 不能包含换行")
    return value


class StudioEmotion(BaseModel):
    """情绪/风格：标签 + 强度 + 可选自由表演指导（导演式）。"""

    model_config = ConfigDict(title="StudioEmotion", extra="forbid")

    tags: list[str] = Field(default_factory=list, max_length=TAG_MAX)
    intensity: float = Field(default=1.0, ge=INTENSITY_RANGE[0], le=INTENSITY_RANGE[1])
    text: str = Field(default="", max_length=GUIDE_MAX_LEN)

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            tag = _clean_text(raw)
            if not tag:
                continue
            if len(tag) > TAG_MAX_LEN:
                raise ValueError(f"情绪标签不能超过 {TAG_MAX_LEN} 字：{tag}")
            if _LINE_BREAK_RE.search(tag):
                raise ValueError("情绪标签不能包含换行")
            if tag not in cleaned:
                cleaned.append(tag)
        if len(cleaned) > TAG_MAX:
            raise ValueError(f"情绪标签最多 {TAG_MAX} 个")
        return cleaned

    @field_validator("text")
    @classmethod
    def _validate_text(cls, value: str) -> str:
        text = _clean_text(value)
        _no_newline(text, "表演指导")
        return text


class StudioInlineTag(BaseModel):
    """行内标签（MiMo ``[音频标签]``/指导括号），``at`` 为原文（不含标签）的码点偏移。"""

    model_config = ConfigDict(title="StudioInlineTag", extra="forbid")

    at: int = Field(ge=0)
    tag: str = Field(min_length=1, max_length=INLINE_TAG_LEN)

    @field_validator("tag")
    @classmethod
    def _validate_tag(cls, value: str) -> str:
        tag = _clean_text(value)
        if not tag:
            raise ValueError("行内标签不能为空")
        if len(tag) > INLINE_TAG_LEN:
            raise ValueError(f"行内标签不能超过 {INLINE_TAG_LEN} 字")
        _no_newline(tag, "行内标签")
        return tag


class StudioLineParams(BaseModel):
    """一句的句级参数（默认值可整体省略；存储只落非默认值）。"""

    model_config = ConfigDict(title="StudioLineParams", extra="forbid")

    emotion: StudioEmotion = Field(default_factory=StudioEmotion)
    pitchSt: float = Field(default=0.0, ge=PITCH_RANGE[0], le=PITCH_RANGE[1])
    rate: float = Field(default=1.0, ge=RATE_RANGE[0], le=RATE_RANGE[1])
    rateMode: RateMode = Field(default="atempo")
    volumeDb: float = Field(default=0.0, ge=VOLUME_RANGE[0], le=VOLUME_RANGE[1])
    pauseBeforeMs: int = Field(default=0, ge=0, le=PAUSE_MAX_MS)
    pauseAfterMs: int = Field(default=0, ge=0, le=PAUSE_MAX_MS)
    inlineTags: list[StudioInlineTag] = Field(default_factory=list, max_length=INLINE_TAG_MAX)

    @field_validator("pitchSt", "rate", "volumeDb", mode="before")
    @classmethod
    def _finite_number(cls, value: Any) -> float:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("参数必须是有限数字")
        return number


def _round(value: float, step: float) -> float:
    return round(round(value / step) * step, 4)


def normalize_params(value: StudioLineParams | dict | None) -> StudioLineParams:
    """校验并归一化：标签去重保序、数值按步长取整、行内标签按位置排序。"""
    if value is None:
        params = StudioLineParams()
    elif isinstance(value, StudioLineParams):
        params = value
    else:
        params = StudioLineParams.model_validate(value)
    tags: list[str] = []
    for tag in params.emotion.tags:
        cleaned = _clean_text(tag)
        if cleaned and cleaned not in tags:
            tags.append(cleaned)
    inline = sorted(params.inlineTags, key=lambda item: (item.at, item.tag))
    return StudioLineParams(
        emotion=StudioEmotion(
            tags=tags,
            intensity=_round(params.emotion.intensity, 0.05),
            text=_clean_text(params.emotion.text),
        ),
        pitchSt=_round(params.pitchSt, 0.25),
        rate=_round(params.rate, 0.01),
        rateMode=params.rateMode,
        volumeDb=_round(params.volumeDb, 0.1),
        pauseBeforeMs=int(params.pauseBeforeMs),
        pauseAfterMs=int(params.pauseAfterMs),
        inlineTags=inline,
    )


def params_to_storage(params: StudioLineParams | dict | None) -> dict[str, Any]:
    """归一化后只保存非默认字段（默认值不进存储，也不污染指纹）。"""
    normalized = normalize_params(params)
    return normalized.model_dump(mode="json", exclude_defaults=True)


def params_from_storage(raw: str | dict | None) -> StudioLineParams:
    """从数据库字段（JSON 字符串）还原为完整参数（缺省字段取默认值）。"""
    if isinstance(raw, str):
        if not raw.strip():
            return StudioLineParams()
        data = json.loads(raw)
    elif isinstance(raw, dict):
        data = raw
    else:
        data = None
    return normalize_params(data)


def params_to_api(params: StudioLineParams | dict | None) -> dict[str, Any]:
    """API 响应里的参数形状：补齐默认值（前端可直接绑定）。"""
    return normalize_params(params).model_dump(mode="json")


def validate_params_for_text(text: str, params: StudioLineParams) -> None:
    """参数与文本的交叉校验：行内标签偏移不得超出原文长度。"""
    limit = len(text)
    for item in params.inlineTags:
        if item.at > limit:
            raise ValueError(f"行内标签位置 {item.at} 超出原文长度 {limit}")


def mimo_model_for(voice_mode: str) -> str:
    if voice_mode == "voicedesign":
        return MIMO_MODEL_VOICEDESIGN
    if voice_mode == "voiceclone":
        return MIMO_MODEL_VOICECLONE
    return MIMO_MODEL_PRESET


def validate_role_voice(
    voice_mode: str,
    voice_id: str,
    voice_description: str,
) -> None:
    """角色音色绑定的完整性校验（不存在的模式直接报错）。"""
    mode = (voice_mode or "preset").strip()
    if mode not in VOICE_MODES:
        raise ValueError(f"未知音色模式：{mode}")
    if mode == "preset" and not _clean_text(voice_id):
        raise ValueError("preset 模式必须指定 voiceId")
    if mode == "voicedesign" and not _clean_text(voice_description):
        raise ValueError("voicedesign 模式必须填写音色描述")
    if mode == "voiceclone" and not _clean_text(voice_id):
        raise ValueError("voiceclone 模式必须指定样本")


def _intensity_word(intensity: float) -> str:
    if intensity >= 1.6:
        return "非常强烈"
    if intensity >= 1.2:
        return "强烈"
    if intensity >= 0.85:
        return "适中"
    if intensity >= 0.55:
        return "克制"
    return "很轻"


def effective_rate_mode(voice_mode: str, params: StudioLineParams) -> RateMode:
    """实际生效的语速模式：voicedesign 无法发指令 → 一律按本地 atempo 处理。"""
    if voice_mode == "voicedesign":
        return "atempo"
    return params.rateMode


def build_style_instruction(params: StudioLineParams) -> str:
    """构造 user 消息的自然语言表演指令（预设/克隆模式使用）。

    完全中性（无标签/无指导/强度 1.0，且语速不产生指令）时返回空串——此时
    不向 MiMo 发送 user 内容，行为与既有阅读器驱动一致。
    - ``rateMode="atempo"``（默认）：语速由本地 atempo 后处理实现，不进入指令；
    - ``rateMode="instruction"``：语速写入指令（更自然但时长偏差大，见 P0 ④/听测）。
    """
    tags = params.emotion.tags
    guide = params.emotion.text
    use_instruction_rate = params.rateMode == "instruction" and params.rate != 1.0
    neutral = (
        not tags
        and not guide
        and params.emotion.intensity == 1.0
        and not use_instruction_rate
    )
    if neutral:
        return ""
    parts: list[str] = []
    if guide:
        parts.append(guide.rstrip("。"))
    tone = "、".join(tags) if tags else "自然"
    parts.append(f"用{tone}的语气说话")
    if params.emotion.intensity != 1.0:
        parts.append(f"情绪强度{_intensity_word(params.emotion.intensity)}")
    if use_instruction_rate:
        percent = int(round(abs(params.rate - 1.0) * 100))
        direction = "快" if params.rate > 1.0 else "慢"
        parts.append(f"语速比平时{direction}{percent}%")
    return "，".join(parts) + "。"


def build_style_tags(params: StudioLineParams) -> list[str]:
    """MiMo ``(风格1 风格2)`` 前缀里的标签（与 emotion.tags 一致）。"""
    return list(params.emotion.tags)


def build_assistant_text(text: str, params: StudioLineParams) -> str:
    """assistant 消息：``(风格 标签)`` 前缀 + 原文（按 at 插入行内标签）。"""
    limit = max(0, len(text))
    pieces: list[str] = []
    cursor = 0
    for item in sorted(params.inlineTags, key=lambda tag: tag.at):
        at = min(max(0, item.at), limit)
        if at < cursor:
            # 同位置标签按排序顺序直接追加，不倒退
            pieces.append(item.tag)
            continue
        pieces.append(text[cursor:at])
        pieces.append(item.tag)
        cursor = at
    pieces.append(text[cursor:])
    body = "".join(pieces)
    tags = build_style_tags(params)
    if tags:
        return f"({' '.join(tags)}){body}"
    return body


def build_user_content(role: dict[str, Any], params: StudioLineParams) -> str:
    """构造 user 消息：voicedesign 只放音色描述；其余放表演指令（可空）。"""
    mode = str(role.get("voice_mode") or "preset")
    if mode == "voicedesign":
        return str(role.get("voice_description") or "").strip()
    return build_style_instruction(params)


def build_cache_fingerprint(
    role: dict[str, Any],
    params: StudioLineParams,
    assistant_text: str,
) -> dict[str, Any]:
    """进 CacheManager ``voice_params`` 的语义指纹（只收真正影响输出的字段）。

    - 不含本地路径/base64（样本用 sample_hash 代替）；
    - 含 ``post_rev`` 与后处理参数（半音偏移、音量、语速）——后处理也属于输出；
      语速对所有模式（含 voicedesign）都有一条生效路径，故 rate 始终入指纹；
    - rate != 1.0 时附 ``rateMode``（实际生效模式）：atempo 走本地后处理，
      instruction 写入 MiMo 指令（voicedesign 无法发指令 → 实际按 atempo，
      指纹与 atempo 相同，不因切换模式造成无谓缓存失效）；
    - voicedesign 模式下 user 是音色描述，情绪强度/指导不发送，也不进指纹；
      情绪标签仍会进入 assistant 前缀，因此照常影响指纹。
    """
    mode = str(role.get("voice_mode") or "preset")
    user_content = build_user_content(role, params)
    fingerprint: dict[str, Any] = {
        "studioRev": STUDIO_REV,
        "postRev": POST_REV,
        "model": mimo_model_for(mode),
        "user": user_content,
        "assistant": assistant_text,
        "pitchSt": params.pitchSt,
        "rate": params.rate,
        "volumeDb": params.volumeDb,
    }
    if params.rate != 1.0:
        fingerprint["rateMode"] = effective_rate_mode(mode, params)
    if mode == "voiceclone":
        fingerprint["sampleHash"] = str(role.get("sample_hash") or "")
    return fingerprint


def emotion_tag_groups() -> list[dict[str, Any]]:
    return [{"label": label, "tags": list(tags)} for label, tags in EMOTION_TAG_GROUPS]


def flat_emotion_tags() -> Iterable[str]:
    for _label, tags in EMOTION_TAG_GROUPS:
        yield from tags
