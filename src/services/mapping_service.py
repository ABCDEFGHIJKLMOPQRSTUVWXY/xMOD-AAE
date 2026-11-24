# -*- coding: utf-8 -*-
"""迁移映射待确认项（P4-06）：把 revision_mapping_pending 行投影成可定位的 DTO。

待确认记录不是错误日志：它是「旧坐标在新修订里没有唯一去处」的显式记录。
前端据此把用户带到原句（按 chapter/para/span 定位）并让人工归属落地，
**不隐藏**、也不按文本猜测。
"""
from __future__ import annotations

import json
import re
from typing import Any

_SEGMENT_REF = re.compile(r"^ch(\d+):p(\d+):s(-?\d+)$")


def _parse_ref(from_ref: str) -> dict[str, int | None]:
    head = (from_ref or "").split("|", 1)[0]
    match = _SEGMENT_REF.match(head)
    if match:
        chapter, para, span = (int(part) for part in match.groups())
        return {"chapterIndex": chapter, "paraIndex": para, "spanIndex": span}
    # progress 记录：源位置形如 "chapter,chunk"。
    prefix = head.split(",", 1)[0]
    chapter = int(prefix) if prefix.isdigit() else None
    return {"chapterIndex": chapter, "paraIndex": None, "spanIndex": None}


class MappingPendingService:
    def __init__(self, repo: Any) -> None:
        self._repo = repo

    def list(self, book_id: str, revision_id: str | None = None) -> list[dict]:
        rows = self._repo.list_revision_pending(book_id, revision_id)
        return [self._dto(row) for row in rows]

    @staticmethod
    def _dto(row: dict) -> dict:
        from_ref = row.get("from_ref") or ""
        try:
            candidates = json.loads(row.get("candidates_json") or "[]")
        except (TypeError, ValueError):
            candidates = []
        if not isinstance(candidates, list):
            candidates = []
        dto = {
            "id": int(row.get("id") or 0),
            "kind": row.get("kind") or "segment",
            "fromRef": from_ref,
            **_parse_ref(from_ref),
            "candidates": [str(item) for item in candidates],
            "reason": row.get("reason") or "",
            "toRevisionId": row.get("to_revision_id") or "",
            "createdAt": row.get("created_at"),
        }
        return dto
