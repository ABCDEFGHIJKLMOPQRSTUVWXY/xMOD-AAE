# -*- coding: utf-8 -*-
"""Context Builder（参考文档 §9、§17.3）。

组装 ContextWindow：previous/current/next 文本 + active_characters +
active_scene + narrative_state + recent_dialogue + retrieved_memory。

Token 预算裁剪（默认 2000 token，中文近似 1 字 ≈ 1 token，系数可配）：
超预算时按优先级丢弃——
  1. retrieved_memory（从末端丢弃）
  2. previous_text 的远端部分（从头裁，保留近端）
  3. next_text 的远端部分（从尾裁，保留近端）
  4. recent_dialogue（丢最旧）
  5. active_characters（按 active_character_limit 截断）

overlap 语义：previous_text 是上一 chunk 正文的尾部（近端），
next_text 是下一 chunk 正文的头部——它们属于相邻 chunk 的正文，
不重复计入本 chunk 的统计（见 chunk_builder 的 global 区间约定）。
"""
from __future__ import annotations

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


def estimate_tokens(text: str, token_per_char: float = 1.0) -> int:
    """粗略 token 估算：中文 1 字 ≈ 1 token（系数可配）。"""
    if not text:
        return 0
    return max(1, int(round(len(text) * token_per_char)))


class ContextBuilder:
    def __init__(
        self,
        budget_tokens: int = 2000,
        token_per_char: float = 1.0,
        overlap_size: int = 500,
        active_character_limit: int = 20,
    ):
        self.budget_tokens = budget_tokens
        self.token_per_char = token_per_char
        self.overlap_size = overlap_size
        self.active_character_limit = active_character_limit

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
    ) -> ContextWindow:
        """组装第 index 个 chunk 的推理环境（含预算裁剪）。"""
        chunk = chunks[index]

        # previous_text：上一 chunk 正文尾部（近端优先，上限为 overlap）
        previous_text = previous_context_text(chunks, index, self.overlap_size)
        if index > 0 and not previous_text:
            previous_text = chunks[index - 1].text

        # next_text：下一 chunk 正文头部
        next_text = next_context_text(chunks, index, self.overlap_size)
        if index < len(chunks) - 1 and not next_text:
            next_text = chunks[index + 1].text

        memory = list(retrieved_memory or [])
        dialogue = list(recent_dialogue or [])
        characters = list(active_characters or [])
        state = narrative_state or NarrativeState()

        previous_text, next_text, memory, dialogue = self._trim(
            chunk_text=chunk.text,
            previous_text=previous_text,
            next_text=next_text,
            memory=memory,
            dialogue=dialogue,
        )
        if self.active_character_limit > 0:
            characters = characters[: self.active_character_limit]

        return ContextWindow(
            chunk=chunk,
            previous_text=previous_text,
            next_text=next_text,
            active_characters=characters,
            active_scene=active_scene,
            narrative_state=state,
            recent_dialogue=dialogue,
            retrieved_memory=memory,
        )

    def _trim(
        self,
        chunk_text: str,
        previous_text: str,
        next_text: str,
        memory: list[str],
        dialogue: list[str],
    ) -> tuple[str, str, list[str], list[str]]:
        """按优先级裁剪到预算内，返回 (previous_text, next_text, memory, dialogue)。"""
        budget = self.budget_tokens
        core = self._tokens(chunk_text)
        if core >= budget:
            # 正文已占满预算：全部上下文丢弃
            return "", "", [], []

        remaining = budget - core
        char_per_token = max(int(self.token_per_char), 1)

        # 1. retrieved_memory：从末端丢弃
        while memory and self._tokens("\n".join(memory)) > remaining // 2:
            memory.pop()

        # 2. previous_text：远端（头部）优先丢弃，保留近端
        prev_target = max(1, (remaining // 2) * char_per_token)
        if len(previous_text) > prev_target:
            previous_text = previous_text[-prev_target:]

        # 3. next_text：远端（尾部）优先丢弃，保留近端
        next_target = max(0, (remaining // 4) * char_per_token)
        if next_target == 0:
            next_text = ""
        elif len(next_text) > next_target:
            next_text = next_text[:next_target]

        # 4. recent_dialogue：丢最旧
        used = self._tokens(previous_text) + self._tokens(next_text)
        while dialogue and used + self._tokens("\n".join(dialogue)) > remaining:
            dialogue.pop(0)

        return previous_text, next_text, memory, dialogue
