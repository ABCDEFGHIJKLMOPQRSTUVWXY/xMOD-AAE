# -*- coding: utf-8 -*-
"""单块原子发布（P1-06）。

一次 chunk 的发布 = 一个事务，顺序固定：

    开事务
    → 复核基线（任务状态/取消序号、人工修订号、文本修订与切块计划）
    → 追加 attempt（候选与结论留档）
    → 校验没通过：只提交 attempt，返回 validation_failed，不碰有效指针
    → 清理本 chunk 的派生行并写入新投影（归属/场景/结果/状态）
    → 有效结果指针指向本 attempt
    提交

基线不成立（任务在取消、人工改过、文本换了修订）→ 返回 stale，**一个字节都不写**。
数据库出错 → 整体回滚并向上抛，调用方能看到失败，不存在「写了一半」。

low_confidence 的安全投影：可以写归属与结果，但不新建角色、不写关系/记忆等
确定性知识（那些等 ok 再说）。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from storage.errors import RepositoryWriteError

UNPUBLISHABLE_STATES = ("cancelling", "cancelled", "failed", "interrupted")


class PublishStale(RuntimeError):
    """基线不成立（取消已确认 / 人工改过 / 文本换了修订），本次不发布。"""

    def __init__(self, reason: str, chunk_id: str = "") -> None:
        self.reason = reason
        self.chunk_id = chunk_id
        super().__init__(f"发布被拒（{reason}）：{chunk_id}")


@dataclass
class PublishBaseline:
    """发布时要求仍然成立的基线；None 表示这一项不约束。"""

    job_id: str | None = None
    cancel_seq: int = 0
    manual_revision: int | None = None
    revision_id: str | None = None
    chunk_plan_id: str | None = None


@dataclass
class PublishOutcome:
    published: bool
    reason: str = ""
    attempt_id: int | None = None
    detail: str = ""
    safe_projection: bool = False

    @property
    def stale(self) -> bool:
        return self.reason.startswith("stale")


def _text_fingerprint(prepared) -> str:
    payload = json.dumps(
        {
            "chunk_id": prepared.chunk_id,
            "text": (prepared.chunk.text if prepared.chunk is not None else ""),
            "manual_revision": getattr(prepared, "manual_revision", None),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def check_baseline(repo, book_id: str, baseline: PublishBaseline) -> str:
    """在事务内复核基线；返回空串表示通过，否则返回 stale 原因。"""
    conn = repo._connect()
    if baseline.job_id:
        row = conn.execute(
            "SELECT state, cancel_seq FROM analysis_jobs WHERE job_id = ?",
            (baseline.job_id,),
        ).fetchone()
        if row is None:
            return "stale:job_missing"
        state = row[0]
        seq = int(row[1] or 0)
        if state in UNPUBLISHABLE_STATES:
            return f"stale:job_{state}"
        if state not in ("queued", "running"):
            return f"stale:job_{state}"
        if seq > int(baseline.cancel_seq or 0):
            return "stale:cancel_requested"

    if baseline.manual_revision is not None:
        row = conn.execute(
            "SELECT COALESCE(manual_revision, 0) FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        current = int(row[0]) if row else 0
        if current != int(baseline.manual_revision):
            return "stale:manual_revision_changed"

    if baseline.revision_id or baseline.chunk_plan_id:
        row = conn.execute(
            "SELECT current_revision_id, current_chunk_plan_id FROM books WHERE id = ?",
            (book_id,),
        ).fetchone()
        current_revision, current_plan = (row[0], row[1]) if row else (None, None)
        if baseline.revision_id and current_revision and current_revision != baseline.revision_id:
            return "stale:revision_changed"
        if baseline.chunk_plan_id and current_plan and current_plan != baseline.chunk_plan_id:
            return "stale:plan_changed"
    return ""


def publish_prepared(
    repo,
    prepared,
    apply_writes,
    baseline: PublishBaseline | None = None,
    *,
    version_id: int | None = None,
) -> PublishOutcome:
    """把候选按「单块一个事务」发布；返回发布结论而不是静默失败。"""
    baseline = baseline or PublishBaseline()
    book_id = prepared.book_id
    identity = repo.get_book_identity(book_id) or {}
    revision_id = baseline.revision_id or identity.get("current_revision_id")
    chunk_plan_id = baseline.chunk_plan_id or identity.get("current_chunk_plan_id")
    if not revision_id or not chunk_plan_id:
        raise RepositoryWriteError(
            "publish_prepared", RuntimeError(f"书 {book_id} 缺少修订/切块计划")
        )

    status = prepared.validation.status
    safe_projection = status != "ok"
    attempt_id: int | None = None

    with repo.transaction():
        reason = check_baseline(repo, book_id, baseline)
        if reason:
            return PublishOutcome(published=False, reason=reason)

        attempt_id = repo.create_attempt(
            book_id,
            revision_id,
            chunk_plan_id,
            prepared.chunk_id,
            verdict=status,
            candidate_json=json.dumps(prepared.raw or {}, ensure_ascii=False),
            job_id=baseline.job_id,
            input_fingerprint=getattr(prepared, "input_fingerprint", "")
            or _text_fingerprint(prepared),
            analyzer_version=prepared.analyzer_version,
            budget_json=json.dumps(
                getattr(prepared, "metadata", {}) or {}, ensure_ascii=False, sort_keys=True
            ),
        )

        # 阶段记录先写：哪怕校验失败，分析/解析/校验发生在哪一步也要留痕
        repo.clear_processing_history(book_id, prepared.chunk_id)
        for stage in prepared.stages:
            handle = repo.start_stage(book_id, prepared.chunk_id, stage.stage)
            repo.finish_stage(handle, stage.status, stage.error_message)

        if not prepared.publishable:
            # 校验没通过的候选只留档：不写任何业务投影，也不动有效指针。
            return PublishOutcome(
                published=False,
                reason="validation_failed",
                attempt_id=attempt_id,
                detail="; ".join(prepared.validation.issues[:5]),
                safe_projection=True,
            )

        apply_writes(
            prepared,
            safe_projection=safe_projection,
            revision_id=revision_id,
            chunk_plan_id=chunk_plan_id,
            attempt_id=attempt_id,
        )
        repo.publish_effective(
            book_id, revision_id, chunk_plan_id, prepared.chunk_id, attempt_id
        )

    return PublishOutcome(
        published=True,
        reason="published",
        attempt_id=attempt_id,
        safe_projection=safe_projection,
    )
