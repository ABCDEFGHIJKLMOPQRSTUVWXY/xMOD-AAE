# -*- coding: utf-8 -*-
"""Memory Compression / Retrieval（参考文档 §17）。

分层：
- Active Memory（§17.1）：S级/Pin 角色 + 当前 Scene 人物 + 最近出现角色
  + 当前相关关系 + 最近摘要 + 必要事实 → 注入 ContextWindow
- Cold Knowledge（§17.2）：长期未出现角色/历史事件保留在 SQLite，
  不删除；实体检测命中时 retrieval → wake → context 注入

检索流程（§17.2）：实体检测（候选实体 + 已知角色名扫描）
→ retrieval（范围化查询）→ wake（刷新 last_seen/status）→ 注入 retrieved_memory。

P2-05 起检索**必须带 RetrievalScope**（书 / 修订 / 切块计划 / 章节 / 块序号）：
角色与别名按首次出现章截断，关系与记忆还要 JOIN 有效结果指针——来源失效
（换修订、换计划、重新发布、失败未发布）的知识不会再进上下文。模块内部不再
直接做「按书全量」查询。

约束：active_character_limit（默认 20）与预算（context_builder 裁剪）共同限制
注入量；行数上限 max_lines 防止单条超长。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from analysis_pipeline.models import ActiveCharacter, AnalysisChunk
from analysis_pipeline.resolution import extract_candidates
from analysis_pipeline.retrieval import (
    RetrievalScope,
    ScopeError,
    ScopedRetrieval,
)
from storage.repository import AnalysisRepository

_DEFAULT_MAX_LINES = 12


@dataclass
class MemorySnapshot:
    active_characters: list[ActiveCharacter] = field(default_factory=list)
    retrieved_memory: list[str] = field(default_factory=list)
    #: 本次检索的范围（排障时能回答「这段上下文属于哪本书哪个修订」）。
    scope: dict = field(default_factory=dict)

    def active_ids(self) -> list[int]:
        return [c.character_id for c in self.active_characters]


class MemoryManager:
    def __init__(
        self,
        repo: AnalysisRepository,
        book_id: str,
        active_character_limit: int = 20,
        wake_window: int = 5,
        retrieval: ScopedRetrieval | None = None,
    ):
        self.repo = repo
        self.book_id = book_id
        self.active_character_limit = active_character_limit
        self.wake_window = wake_window
        self.retrieval = retrieval or ScopedRetrieval(repo)

    # ── 检索与注入 ─────────────────────────────────────────────────
    def retrieve(
        self,
        chunk: AnalysisChunk,
        state,
        active_characters: list[ActiveCharacter],
        scope: RetrievalScope,
        max_lines: int = _DEFAULT_MAX_LINES,
        semantic=None,
    ) -> MemorySnapshot:
        """组装 Active Memory（含 Cold → Wake）。scope 必填。

        semantic（P6-02，可选）：给定时改用混合检索——候选集不变，语义命中
        排到前面并补进注入清单；未给定就是原来的结构化检索。
        """
        if not isinstance(scope, RetrievalScope):
            raise ScopeError("MemoryManager.retrieve 需要 RetrievalScope（范围必填）")
        if scope.book_id != self.book_id:
            raise ScopeError(
                f"检索范围与书不一致: scope={scope.book_id}, manager={self.book_id}"
            )

        active = list(active_characters)
        seen_ids = {c.character_id for c in active}

        # S级/Pin 角色常驻；其余角色必须已在本章之前出现。
        for row in self.retrieval.characters(scope):
            if not row.get("pinned"):
                continue
            if row["id"] not in seen_ids:
                active.append(
                    ActiveCharacter(
                        character_id=row["id"],
                        name=row.get("canonical_name") or row["name"],
                        role_type=row.get("role_type", "未知"),
                        status=row.get("status", "active"),
                    )
                )
                seen_ids.add(row["id"])

        lines: list[str] = []

        # 实体检测 → cold 角色唤醒（只用范围内的角色与别名）
        entities = self._detect_entities(chunk, seen_ids, scope)
        for char in entities:
            lines.append(self._wake_line(char, chunk.sequence))
            if char["id"] not in seen_ids and len(active) < self.active_character_limit:
                active.append(
                    ActiveCharacter(
                        character_id=char["id"],
                        name=char.get("canonical_name") or char["name"],
                        role_type=char.get("role_type", "未知"),
                        status="active",
                    )
                )
                seen_ids.add(char["id"])

        # 最近摘要与必要事实（来源必须仍有效且不超前）
        known_facts = set(state.important_facts or [])
        if semantic is None:
            memory_rows = self.retrieval.memory_items(scope, limit=50)
        else:
            memory_rows = self.retrieval.memory_items_hybrid(
                scope, semantic=semantic, query_text=chunk.text
            )
        for row in memory_rows:
            if row["content"] in known_facts:
                continue
            if row["item_type"] == "fact":
                lines.append(f"事实：{row['content']}")
            elif row["item_type"] == "event":
                lines.append(f"事件：{row['content']}")
            known_facts.add(row["content"])

        # 当前相关关系（涉及活跃角色；来源同样要求仍有效）
        if active:
            active_ids = {c.character_id for c in active}
            for rel in self.retrieval.relationships(scope):
                if (
                    rel["character_a"] in active_ids
                    or rel["character_b"] in active_ids
                ):
                    lines.append(
                        f"关系：{self._char_name(rel['character_a'])} — "
                        f"{self._char_name(rel['character_b'])}："
                        f"{rel['relationship_type'] or '?'}"
                        f"{('（' + rel['status'] + '）') if rel['status'] else ''}"
                    )

        return MemorySnapshot(
            active_characters=active[: self.active_character_limit],
            retrieved_memory=lines[:max_lines],
            scope={
                "book_id": scope.book_id,
                "revision_id": scope.revision_id,
                "chunk_plan_id": scope.chunk_plan_id,
                "chapter_index": scope.chapter_index,
                "chunk_sequence": scope.chunk_sequence,
            },
        )

    # ── 状态维护 ───────────────────────────────────────────────────
    def after_chunk(self, chunk_sequence: int, active_ids: list[int]):
        """chunk 结束后维护角色状态：
        出现过的角色刷新 last_seen/appearance_count；
        长期未出现（非 Pin）→ cold（不删除，保留在 Knowledge Base）。"""
        for cid in active_ids:
            row = self.repo.get_character(cid)
            if row is None:
                continue
            self.repo.update_character(
                cid,
                last_seen=str(chunk_sequence),
                appearance_count=int(row.get("appearance_count", 0) or 0) + 1,
            )
        window = max(1, self.wake_window)
        rows = self.repo._rows(
            """SELECT * FROM characters
               WHERE book_id = ? AND pinned = 0
                 AND (status = 'active' OR status = 'cold')
                 AND (last_seen = '' OR CAST(last_seen AS INTEGER) < ? - ?)""",
            (self.book_id, chunk_sequence, window),
        )
        active_set = set(active_ids)
        for row in rows:
            if row["id"] in active_set:
                continue
            if row["status"] != "cold":
                self.repo.update_character(row["id"], status="cold")

    # ── 内部工具 ───────────────────────────────────────────────────
    def _detect_entities(
        self,
        chunk: AnalysisChunk,
        seen_ids: set[int],
        scope: RetrievalScope,
    ) -> list[dict]:
        """实体检测：候选实体 + 范围内已知角色名/别名扫描（cold 优先唤醒）。"""
        names = {c["name"] for c in extract_candidates(chunk.text)}
        found: list[dict] = []
        rows = self.retrieval.characters(scope)
        aliases_by_char = self.retrieval.aliases(scope)
        for row in rows:
            if row["id"] in seen_ids:
                continue
            hit = (
                row["name"] in chunk.text
                or (row.get("canonical_name") and row["canonical_name"] in chunk.text)
            )
            if not hit:
                hit = any(
                    alias in chunk.text
                    for alias in aliases_by_char.get(row["id"], ())
                )
            if not hit and row["name"] in names:
                hit = True
            if hit:
                found.append(row)
        return found

    def _wake_line(self, char: dict, chunk_sequence: int) -> str:
        last_seen = char.get("last_seen", "") or "?"
        summary = char.get("summary", "") or "（无画像）"
        name = char.get("canonical_name") or char["name"]
        line = f"角色「{name}」（{char.get('role_type', '未知')}）：{summary}"
        if last_seen != "?":
            line += f"（上次出现于第 {last_seen} 块）"
        # wake：刷新出现信息
        self.repo.update_character(
            char["id"],
            status="active",
            last_seen=str(chunk_sequence),
        )
        return line

    def _char_name(self, character_id: int) -> str:
        row = self.repo.get_character(character_id)
        if row is None:
            return f"#{character_id}"
        return row.get("canonical_name") or row["name"]
