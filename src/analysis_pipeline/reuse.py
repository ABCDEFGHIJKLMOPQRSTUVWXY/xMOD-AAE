# -*- coding: utf-8 -*-
"""分析结果复用判定（P2-06）。

复用必须由**完整输入指纹**证明，而不是「这块曾经成功过」：

    chunk 文本 + 人工修订号 + 修订 + 切块计划 + 计划指纹（模型/提示词/切块/预算）

调用方另需确认该块没有被标 stale（上游改动传播被截断的块）。任何一项对不上
都重跑——宁可多花一次调用，也不把旧结果当成新输入。
"""
from __future__ import annotations

import hashlib
import json

#: 指纹版本。旧 attempt 存的是 v1（仅 chunk_id/文本/人工修订），与新版本不等，
#: 因此升级后第一次分析会保守地全部重跑（见 docs 的语义变更说明）。
INPUT_FINGERPRINT_VERSION = "input-v2"


def input_fingerprint(
    *,
    chunk_id: str,
    text: str,
    manual_revision: int,
    revision_id: str,
    chunk_plan_id: str,
    plan_fingerprint: str,
) -> str:
    payload = json.dumps(
        {
            "version": INPUT_FINGERPRINT_VERSION,
            "chunk_id": chunk_id,
            "text": text or "",
            "manual_revision": int(manual_revision or 0),
            "revision_id": revision_id or "",
            "chunk_plan_id": chunk_plan_id or "",
            "plan_fingerprint": plan_fingerprint or "",
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def expected_fingerprint(
    chunk,
    *,
    revision_id: str,
    chunk_plan_id: str,
    plan_fingerprint: str,
    manual_revision: int,
) -> str:
    return input_fingerprint(
        chunk_id=getattr(chunk, "chunk_id", ""),
        text=getattr(chunk, "text", ""),
        manual_revision=manual_revision,
        revision_id=revision_id,
        chunk_plan_id=chunk_plan_id,
        plan_fingerprint=plan_fingerprint,
    )


def is_stale(
    repo,
    *,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
    chunk_id: str,
) -> bool:
    rows = repo._rows(
        """SELECT 1 FROM stale_chunk_marks
           WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
             AND chunk_id = ?""",
        (book_id, revision_id, chunk_plan_id, chunk_id),
    )
    return bool(rows)


def reusable_attempt(
    repo,
    *,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
    chunk_id: str,
    fingerprint: str,
) -> dict | None:
    """返回可复用的有效 attempt；None 表示必须重跑。"""
    if not fingerprint or not revision_id or not chunk_plan_id:
        return None
    if is_stale(
        repo,
        book_id=book_id,
        revision_id=revision_id,
        chunk_plan_id=chunk_plan_id,
        chunk_id=chunk_id,
    ):
        return None
    effective = repo.get_effective_result(
        book_id, revision_id, chunk_plan_id, chunk_id
    )
    if effective is None:
        return None
    attempt = repo.get_attempt(int(effective["attempt_id"]))
    if attempt is None:
        return None
    if attempt.get("verdict") not in ("ok", "low_confidence"):
        return None
    if attempt.get("input_fingerprint") != fingerprint:
        return None
    return attempt
