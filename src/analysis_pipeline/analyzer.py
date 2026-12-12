# -*- coding: utf-8 -*-
"""LLM 结构化分析（参考文档 §18）。

- segment_id 由程序生成并注入对白清单，LLM 禁止发明定位；
- 复用 V1 LLMAnalyzer 的底层调用（组合注入 callable）：
  JSON 模式 + 4xx 重试 + 解析失败自纠错（一次）；
- 输出经最小结构归一；**清单外的 segment_id 保留并标记 invented**（P1-03），
  由 validator 判为硬失败——先过滤再宣称「完整覆盖」会掩盖模型错误。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from analysis_pipeline.models import ContextWindow

PROMPT_VERSION = "speaker-v1.1"
ANALYZER_VERSION = "0.2"


@dataclass(frozen=True)
class ExtractionFlags:
    """高级知识抽取的逐项开关（P6-03）。

    默认全开 = 改造前行为；关闭一项就追加禁用指令，并在解析/发布两侧丢弃该字段，
    模型「不听话」也不会把禁用知识写进库。
    """

    facts: bool = True
    events: bool = True
    relationships: bool = True

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any] | None) -> "ExtractionFlags":
        data = settings or {}

        def enabled(key: str) -> bool:
            raw = str(data.get(key, "on") or "on").strip().lower()
            return raw not in {"off", "0", "false", "no", "disabled"}

        return cls(
            facts=enabled("extract_facts"),
            events=enabled("extract_events"),
            relationships=enabled("extract_relationships"),
        )

    @property
    def all_enabled(self) -> bool:
        return self.facts and self.events and self.relationships

    def disabled_fields(self) -> list[str]:
        """被禁用的**输出字段名**（与提示词里的 JSON 键一致）。"""
        fields: list[str] = []
        if not self.relationships:
            fields.append("relationship_updates")
        if not self.events:
            fields.append("events")
        if not self.facts:
            fields.append("facts")
        return fields

    def as_dict(self) -> dict:
        return {
            "facts": self.facts,
            "events": self.events,
            "relationships": self.relationships,
        }


def build_system_prompt(flags: ExtractionFlags) -> str:
    """系统提示词：默认原样返回全量版（保证既有提示词零漂移）。

    有禁用项时只在末尾追加一段禁用指令——不重排 schema，前缀缓存与既有版本
    都不受影响，节省体现在输出侧（模型不再生成这些 section）。
    """
    if flags.all_enabled:
        return _SYSTEM_PROMPT
    disabled = "、".join(flags.disabled_fields())
    return (
        _SYSTEM_PROMPT
        + "\n\n本次分析禁用以下输出字段："
        + disabled
        + "。这些字段必须输出为空数组 []，不得包含任何内容。"
    )

_SYSTEM_PROMPT = """你是文学分析助手。给定一段小说文本与上下文，输出结构化 JSON 分析结果。
规则：
1. 文本中的【对话N】...【/对话】标记对白位置。对【对白清单】给出的每个 segment_id 恰好输出一条归属，照抄 ID，不添加清单外的 ID。
2. 结合对白前后的说话动作、对话轮次和人工修正判断说话人，区分说话人与被称呼的人。已知角色用【活跃角色】中给出且对应同一人的 speaker_id 和正式名。其他角色的 speaker_id 留空；证据不足时 speaker_name 写“未知”并降低置信度，禁止用“他/她/它”等代词或猜测人名。
3. confidence 取值 0.0 到 1.0。
4. 只输出一个 JSON 对象，禁止输出任何其他文字、解释、markdown 代码块或原文。
5. 若有【已知对白归属】（人工修正），保持该 segment_id 的指定说话人，再用这些归属辅助判断相邻对白。人工修正只适用于明确列出的对白。

严格输出格式：
{"block_summary": "本块核心事件摘要",
 "scenes": [{"summary": "场景摘要", "location": "地点", "time_context": "时间", "confidence": 0.85, "characters": ["角色名"]}],
 "dialogues": [{"segment_id": "ch0:p2:s1", "speaker_id": "char_003", "speaker_name": "张三", "confidence": 0.94, "tone": "平静"}],
 "new_characters": [{"name": "新角色名", "aliases": ["称呼"], "role_type": "主角/配角/龙套/未知", "description": "一句话描述"}],
 "character_updates": [{"name": "角色名", "speaking_style": "风格", "summary": "描述", "role_type": "主角/配角/龙套/未知"}],
 "relationship_updates": [{"character_a": "甲", "character_b": "乙", "relationship_type": "师徒", "status": "当前状态"}],
 "events": ["事件1", "事件2"],
 "facts": ["事实1", "事实2"]}"""

_RETRY_PROMPT = """你刚才的回复不符合要求：没有输出可解析的 JSON。
请重新分析，但这次只输出一个 JSON 对象，格式与之前完全一致，
绝对不要包含任何其他文字、解释、代码块或原文。"""


def build_analysis_prompt(
    context: ContextWindow,
    marked_text: str,
    segment_list: list[dict],
) -> str:
    """组装分析提示词（Chunk + Context + Memory + Narrative State）。"""
    parts: list[str] = []
    if context.previous_text:
        parts.append(f"【前文】\n{context.previous_text}")
    parts.append(f"【当前分析块】\n{marked_text}")
    if context.next_text:
        parts.append(f"【后文】\n{context.next_text}")
    if context.active_characters:
        names = "、".join(c.prompt_label for c in context.active_characters)
        parts.append(f"【活跃角色】\n{names}")
    if context.active_scene:
        scene = context.active_scene
        parts.append(
            f"【当前场景】\n地点：{scene.location or '未知'}，"
            f"时间：{scene.time_context or '未知'}，摘要：{scene.summary or '未知'}"
        )
    state = context.narrative_state
    if state.major_events or state.recent_summary or state.important_facts:
        state_lines = [f"最近摘要：{state.recent_summary}"] if state.recent_summary else []
        state_lines += [f"重大事件：{e}" for e in state.major_events]
        state_lines += [f"已知事实：{f}" for f in state.important_facts]
        if state_lines:
            parts.append("【叙事状态】\n" + "\n".join(state_lines))
    if context.recent_dialogue:
        parts.append("【最近对白】\n" + "\n".join(context.recent_dialogue))
    if context.retrieved_memory:
        parts.append("【记忆】\n" + "\n".join(context.retrieved_memory))

    if context.manual_attributions:
        parts.append(
            "【已知对白归属】（人工修正，必须保持，禁止更改以下 segment_id 的说话人）\n"
            + "\n".join(context.manual_attributions)
        )
    mapping_lines = [
        f"【对话{n}】→ segment_id: {seg['segment_id']}"
        for n, seg in enumerate(segment_list, start=1)
    ]
    parts.append("【对白清单】（segment_id 仅可使用以下值）\n" + "\n".join(mapping_lines))
    return "\n\n".join(parts)


def make_llm_caller(settings: dict[str, str]) -> Callable:
    """组合 V1 LLMAnalyzer 的底层调用（JSON 模式 + 4xx 重试）。

    返回 call(messages, system_prompt, timeout_sec) -> dict | list | None。
    """
    from character_engine.llm_analyzer import LLMAnalyzer

    analyzer = LLMAnalyzer(settings)

    def call(
        messages: list[dict],
        system_prompt: str = "",
        timeout_sec: float = 120.0,
    ) -> dict | list | None:
        return analyzer._call_llm(
            messages,
            system_prompt=system_prompt,
            timeout_sec=timeout_sec,
        )

    call.last_usage = lambda: getattr(analyzer, "last_usage", None)
    return call


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


class Analyzer:
    """LLM 结构化分析器（Speaker / Scene / Character 输出）。"""

    def __init__(
        self,
        call_llm: Callable,
        timeout_sec: float = 120.0,
        system_prompt: str | None = None,
        extraction: ExtractionFlags | None = None,
    ):
        self._call_llm = call_llm
        self._timeout_sec = timeout_sec
        self._extraction = extraction or ExtractionFlags()
        self._system_prompt = (
            system_prompt
            if system_prompt is not None
            else build_system_prompt(self._extraction)
        )
        #: 最近一次调用实测用量（网关返回才有；与预算估算分开记录）。
        self.last_usage: dict | None = None
        #: 最近一次调用的实际尝试次数（格式自纠错会到 2）。
        self.last_attempts: int = 0

    def analyze_chunk(
        self,
        context: ContextWindow,
        marked_text: str,
        segment_list: list[dict],
    ) -> dict | None:
        """分析单个 chunk，返回归一化后的结构化 dict（失败返回 None）。

        Args:
            marked_text: 注入【对话N】标记的正文。
            segment_list: [{"segment_id", "text"}]，与标记一一对应。
        """
        user_content = build_analysis_prompt(
            context, marked_text, segment_list
        )
        messages: list[dict] = [{"role": "user", "content": user_content}]
        self.last_attempts = 1
        result = self._call_llm(
            messages,
            system_prompt=self._system_prompt,
            timeout_sec=self._timeout_sec,
        )
        if result is None:
            # 自纠错：要求仅输出 JSON 重试一次
            print(
                "[Analyzer] no parseable JSON; retrying once with correction",
                file=__import__("sys").stderr,
            )
            self.last_attempts = 2
            result = self._call_llm(
                [
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": "（请重新只输出 JSON）"},
                    {"role": "user", "content": _RETRY_PROMPT},
                ],
                system_prompt=self._system_prompt,
                timeout_sec=self._timeout_sec,
            )
        self.last_usage = self._read_usage()
        if not isinstance(result, dict):
            return None
        return self._mask_disabled(
            self._normalize(result, {s["segment_id"] for s in segment_list})
        )

    def _mask_disabled(self, normalized: dict) -> dict:
        """禁用项一律清空：不依赖模型是否遵守提示词（P6-03）。"""
        for field_name in self._extraction.disabled_fields():
            normalized[field_name] = []
        return normalized

    def _read_usage(self) -> dict | None:
        """调用方若带上 last_usage() 就取实测用量；没有返回 None，不伪造。"""
        getter = getattr(self._call_llm, "last_usage", None)
        if not callable(getter):
            return None
        try:
            usage = getter()
        except Exception:
            return None
        return usage if isinstance(usage, dict) and usage else None

    def _normalize(self, raw: dict, known_segment_ids: set[str]) -> dict:
        """最小结构归一：类型兜底，**不丢弃**清单外的 segment_id。

        伪造 ID 保留在候选里并标记 invented，交给 validator 判硬失败；
        提前丢掉它会让「覆盖缺失」掩盖真正的原因（P1-03）。
        """
        dialogues: list[dict] = []
        for item in raw.get("dialogues", []) or []:
            if not isinstance(item, dict):
                continue
            segment_id = str(item.get("segment_id", ""))
            invented = segment_id not in known_segment_ids
            if invented:
                print(
                    f"[Analyzer] invented segment_id kept for validation: {segment_id!r}",
                    file=__import__("sys").stderr,
                )
            dialogues.append(
                {
                    "segment_id": segment_id,
                    "speaker_id": str(item.get("speaker_id") or "").strip(),
                    "speaker_name": str(item.get("speaker_name") or "").strip(),
                    "confidence": _as_float(item.get("confidence")),
                    "tone": str(item.get("tone", "")),
                    "text": str(item.get("text", "")),
                    "invented": invented,
                }
            )

        scenes: list[dict] = []
        for item in raw.get("scenes", []) or []:
            if isinstance(item, dict):
                scenes.append(
                    {
                        "summary": str(item.get("summary", "")),
                        "location": str(item.get("location", "")),
                        "time_context": str(item.get("time_context", "")),
                        "characters": [str(c) for c in item.get("characters", []) or []],
                        # LLM 自评置信度（§15）；缺省 0 交由 pipeline 与规则
                        # 检测器的置信度融合，不再一律写死 0.0。
                        "confidence": _as_float(item.get("confidence")),
                    }
                )

        new_characters: list[dict] = []
        for item in raw.get("new_characters", []) or []:
            if isinstance(item, dict) and item.get("name"):
                new_characters.append(
                    {
                        "name": str(item["name"]).strip(),
                        "aliases": [a.strip() for a in item.get("aliases", []) or [] if isinstance(a, str)],
                        "role_type": str(item.get("role_type", "未知")),
                        "description": str(item.get("description", "")),
                    }
                )

        return {
            "block_summary": str(raw.get("block_summary", "")),
            "scenes": scenes,
            "dialogues": dialogues,
            "new_characters": new_characters,
            "character_updates": [
                d for d in (raw.get("character_updates", []) or []) if isinstance(d, dict)
            ],
            "relationship_updates": [
                d for d in (raw.get("relationship_updates", []) or []) if isinstance(d, dict)
            ],
            "events": [str(e) for e in (raw.get("events", []) or [])],
            "facts": [str(f) for f in (raw.get("facts", []) or [])],
        }
