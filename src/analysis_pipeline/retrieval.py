# -*- coding: utf-8 -*-
"""按书 / 修订 / 切块计划 / 进度约束的检索（P2-05）。

分析上下文里能注入的只有「此刻已经成立」的知识：

- 角色与别名：首次出现章 <= 当前章（pinned 角色是用户的显式决定，例外放行，
  但它的别名仍按位置过滤）；
- 关系与记忆：除了位置，还要求来源尝试**仍是有效结果**——JOIN
  effective_chunk_results 比对 (revision, plan, attempt)。换修订、换计划、
  重新发布都会让旧来源自动失效，不需要额外清理；
- 旧库没有来源位置的行（迁移 v10 之前写入且无法回填）默认不注入：
  不把「不知道从哪来的知识」当确定事实。

范围参数是**必填**：少了 book/revision/plan 直接抛 ScopeError，不做「缺省全库」
的兜底——那正是跨书/越章泄漏的来源。
"""
from __future__ import annotations

from dataclasses import dataclass

from storage.repository import AnalysisRepository


class ScopeError(ValueError):
    """检索范围缺失或不合法：拒绝执行，不退回全库查询。"""


@dataclass(frozen=True)
class RetrievalScope:
    """一次检索的硬边界。四个维度缺一不可。"""

    book_id: str
    revision_id: str
    chunk_plan_id: str
    chapter_index: int
    chunk_sequence: int

    def __post_init__(self) -> None:
        missing = [
            name
            for name in ("book_id", "revision_id", "chunk_plan_id")
            if not str(getattr(self, name) or "").strip()
        ]
        if missing:
            raise ScopeError(f"检索范围缺少必填字段: {', '.join(missing)}")
        if int(self.chapter_index) < 0 or int(self.chunk_sequence) < 0:
            raise ScopeError(
                f"检索位置非法: chapter={self.chapter_index}, sequence={self.chunk_sequence}"
            )


class ScopedRetrieval:
    """范围化检索的唯一入口；MemoryManager 只经它取知识。"""

    def __init__(self, repo: AnalysisRepository):
        self.repo = repo

    def characters(self, scope: RetrievalScope) -> list[dict]:
        return self.repo._rows(
            """SELECT * FROM characters
               WHERE book_id = ?
                 AND (pinned = 1 OR (first_seen_chapter IS NOT NULL
                                     AND first_seen_chapter <= ?))
               ORDER BY CAST(COALESCE(NULLIF(last_seen, ''), '0') AS INTEGER) ASC""",
            (scope.book_id, scope.chapter_index),
        )

    def aliases(self, scope: RetrievalScope) -> dict[int, list[str]]:
        rows = self.repo._rows(
            """SELECT a.character_id, a.alias FROM character_aliases a
               JOIN characters c ON c.id = a.character_id
               WHERE c.book_id = ?
                 AND (c.pinned = 1 OR (
                      COALESCE(a.first_seen_chapter, c.first_seen_chapter) IS NOT NULL
                      AND COALESCE(a.first_seen_chapter, c.first_seen_chapter) <= ?))
               ORDER BY a.id""",
            (scope.book_id, scope.chapter_index),
        )
        by_character: dict[int, list[str]] = {}
        for row in rows:
            by_character.setdefault(row["character_id"], []).append(row["alias"])
        return by_character

    def relationships(self, scope: RetrievalScope) -> list[dict]:
        """关系必须是「本章之前已成立」且来源尝试仍是当前有效结果。"""
        return self.repo._rows(
            """SELECT r.* FROM relationships r
               JOIN effective_chunk_results e
                 ON e.book_id = r.book_id
                AND e.revision_id = r.source_revision_id
                AND e.chunk_plan_id = r.source_chunk_plan_id
                AND e.attempt_id = r.source_attempt_id
               JOIN analysis_attempts a ON a.attempt_id = r.source_attempt_id
               WHERE r.book_id = ?
                 AND r.first_seen_chapter IS NOT NULL
                 AND r.first_seen_chapter <= ?
                 AND NOT EXISTS (
                     SELECT 1 FROM stale_chunk_marks st
                     WHERE st.book_id = r.book_id
                       AND st.revision_id = a.revision_id
                       AND st.chunk_plan_id = a.chunk_plan_id
                       AND st.chunk_id = a.chunk_id)
               ORDER BY r.id""",
            (scope.book_id, scope.chapter_index),
        )

    def memory_items(
        self, scope: RetrievalScope, limit: int | None = 100
    ) -> list[dict]:
        """事实/事件：同书同修订同计划、进度不超前、来源尝试仍有效。

        limit=None 返回全部候选（向量重排要用同一份已授权候选集）。
        """
        sql = """SELECT m.* FROM memory_items m
               JOIN effective_chunk_results e
                 ON e.book_id = m.book_id
                AND e.revision_id = m.source_revision_id
                AND e.chunk_plan_id = m.source_chunk_plan_id
                AND e.attempt_id = m.source_attempt_id
               WHERE m.book_id = ? AND m.status = 'active'
                 AND m.source_revision_id = ? AND m.source_chunk_plan_id = ?
                 AND m.source_chunk_sequence IS NOT NULL
                 AND m.source_chunk_sequence <= ?
                 AND NOT EXISTS (
                     SELECT 1 FROM stale_chunk_marks st
                     WHERE st.book_id = m.book_id
                       AND st.revision_id = m.source_revision_id
                       AND st.chunk_plan_id = m.source_chunk_plan_id
                       AND st.chunk_id = m.source_chunk_id)
               ORDER BY m.priority DESC, m.id"""
        params: list = [
            scope.book_id,
            scope.revision_id,
            scope.chunk_plan_id,
            scope.chunk_sequence,
        ]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return self.repo._rows(sql, tuple(params))

    def memory_items_hybrid(
        self,
        scope: RetrievalScope,
        *,
        semantic,
        query_text: str,
        limit: int = 50,
        semantic_limit: int = 6,
    ) -> list[dict]:
        """结构化候选 + 语义重排补充（P6-02）。

        候选集**仍然**由 memory_items 的过滤条件决定（书/修订/计划/进度/来源
        有效/stale）；向量只在其中排先后，不可能召回范围外的知识。embedding
        失败时退回纯结构化结果，主流程不受影响。
        """
        candidates = self.memory_items(scope, limit=None)
        structured = candidates[: max(0, int(limit))]
        try:
            extra = semantic.rank(candidates, query_text, semantic_limit)
        except Exception:  # noqa: BLE001 - 可选增强不能拖垮主流程
            return structured
        seen = {int(row["id"]) for row in structured}
        fresh = [row for row in extra if int(row["id"]) not in seen]
        # 语义命中优先注入（否则会被 max_lines 截断），结构化结果补齐剩余额度。
        return fresh + structured
