# -*- coding: utf-8 -*-
"""Context Builder（参考文档 §9、§17.3）。

组装 ContextWindow：previous/current/next 文本 + active_characters +
active_scene + narrative_state + recent_dialogue + retrieved_memory。

预算（P2-04）：总预算先扣掉输出预留，再按「必要上下文 → 正文 → 弹性上下文」
分配。必要上下文 = 人工约束 + 活跃角色 + 场景 + 叙事状态 + 近期对白；它们和
正文一起超预算时抛 BudgetError，**不再**像旧实现那样把上下文全部清空。
弹性上下文按 previous 1/2、next 1/4、memory 1/4 分配，超出部分按远端优先裁剪：
memory 从末端丢、previous 从头部裁、next 从尾部裁。

overlap 语义：previous_text 是上一 chunk 正文的尾部（近端），
next_text 是下一 chunk 正文的头部——它们属于相邻 chunk 的正文，
不重复计入本 chunk 的统计（见 chunk_builder 的 global 区间约定）。
"""
from __future__ import annotations

from analysis_pipeline.budget import (
    DEFAULT_OUTPUT_RESERVE_TOKENS,
    DEFAULT_REQUEST_BUDGET_TOKENS,
    BudgetPlan,
    estimate_tokens,
    plan_request,
)
from analysis_pipeline.chunk_builder import (
    next_context_text,
    previous_context_text,
)
from analysis_pipeline.models import (
    ActiveCharacter,
    AnalysisChunk,
    ContextWindow,
    NarrativeState,
    SceneInfo,
)

__all__ = ["ContextBuilder", "estimate_tokens", "BudgetPlan"]


class ContextBuilder:
    def __init__(
        self,
        budget_tokens: int = DEFAULT_REQUEST_BUDGET_TOKENS,
        token_per_char: float = 1.0,
        overlap_size: int = 500,
        active_character_limit: int = 20,
        output_reserve_tokens: int = DEFAULT_OUTPUT_RESERVE_TOKENS,
    ):
        self.budget_tokens = budget_tokens
        self.token_per_char = token_per_char
        self.overlap_size = overlap_size
        self.active_character_limit = active_character_limit
        self.output_reserve_tokens = output_reserve_tokens

    def _tokens(self, text: str) -> int:
        return estimate_tokens(text, self.token_per_char)

    def build(
        self,
        chunks: list[AnalysisChunk],
        index: int,
        narrative_state: NarrativeState | None = None,
        active_scene: SceneInfo | None = None,
        active_characters: list[ActiveCharacter] | None = None,
        recent_dialogue: list[str] | None = None,
        retrieved_memory: list[str] | None = None,
        manual_attributions: list[str] | None = None,
    ) -> ContextWindow:
        """组装第 index 个 chunk 的推理环境（含预算分配）。"""
        chunk = chunks[index]

        previous_text = previous_context_text(chunks, index, self.overlap_size)
        if index > 0 and not previous_text:
            previous_text = chunks[index - 1].text

        next_text = next_context_text(chunks, index, self.overlap_size)
        if index < len(chunks) - 1 and not next_text:
            next_text = chunks[index + 1].text

        memory = list(retrieved_memory or [])
        dialogue = list(recent_dialogue or [])
        characters = list(active_characters or [])
        manual = list(manual_attributions or [])
        state = narrative_state or NarrativeState()
        if self.active_character_limit > 0:
            characters = characters[: self.active_character_limit]

        plan = plan_request(
            total_tokens=self.budget_tokens,
            output_reserve_tokens=self.output_reserve_tokens,
            body_tokens=self._tokens(chunk.text),
            necessary_tokens=self._tokens(
                self._fixed_text(characters, active_scene, state, dialogue, manual)
            ),
            token_per_char=self.token_per_char,
        )
        previous_text, next_text, memory = self._allocate(
            plan, previous_text, next_text, memory
        )

        window = ContextWindow(
            chunk=chunk,
            previous_text=previous_text,
            next_text=next_text,
            active_characters=characters,
            active_scene=active_scene,
            narrative_state=state,
            recent_dialogue=dialogue,
            retrieved_memory=memory,
            manual_attributions=manual,
            budget=plan.as_dict(),
        )
        window.budget["estimated_prompt_tokens"] = self._estimate_window(window)
        return window

    # ── 预算辅助 ────────────────────────────────────────────────────
    @staticmethod
    def _fixed_text(
        characters: list[ActiveCharacter],
        scene: SceneInfo | None,
        state: NarrativeState,
        dialogue: list[str],
        manual: list[str],
    ) -> str:
        """必要上下文在提示词里的近似文本（用于估算，不用于拼装）。"""
        parts: list[str] = []
        if characters:
            parts.append("、".join(f"{c.name}({c.role_type})" for c in characters))
        if scene is not None:
            parts.append(
                f"地点：{scene.location or '未知'}，时间：{scene.time_context or '未知'}，"
                f"摘要：{scene.summary or '未知'}"
            )
        state_lines: list[str] = []
        if state.recent_summary:
            state_lines.append(f"最近摘要：{state.recent_summary}")
        state_lines += [f"重大事件：{item}" for item in state.major_events]
        state_lines += [f"已知事实：{item}" for item in state.important_facts]
        parts.extend(state_lines)
        parts.extend(dialogue)
        parts.extend(manual)
        return "\n".join(parts)

    def _allocate(
        self,
        plan: BudgetPlan,
        previous_text: str,
        next_text: str,
        memory: list[str],
    ) -> tuple[str, str, list[str]]:
        """把弹性额度分给 previous/next/memory；必要部分不受影响。"""
        kept: list[str] = []
        used = 0
        for item in reversed(memory):
            cost = self._tokens(item)
            if used + cost > plan.memory_tokens:
                break
            kept.append(item)
            used += cost
        memory = list(reversed(kept))

        previous_chars = plan.chars(plan.previous_tokens)
        previous_text = previous_text[-previous_chars:] if previous_chars > 0 else ""

        next_chars = plan.chars(plan.next_tokens)
        next_text = next_text[:next_chars] if next_chars > 0 else ""
        return previous_text, next_text, memory

    def _estimate_window(self, window: ContextWindow) -> int:
        """组装后的近似提示词 token（含正文与全部上下文）。"""
        total = self._tokens(window.chunk.text)
        total += self._tokens(window.previous_text)
        total += self._tokens(window.next_text)
        total += self._tokens(
            self._fixed_text(
                window.active_characters,
                window.active_scene,
                window.narrative_state,
                window.recent_dialogue,
                window.manual_attributions,
            )
        )
        total += sum(self._tokens(item) for item in window.retrieved_memory)
        return total
