# -*- coding: utf-8 -*-
"""legacy 身份登记（P1-02）。

旧库只有「书 + 章节/段 + 逐块分析结果」，没有修订、切块计划与 attempt 的概念。
P1 不重解析文本，只把已有结构登记成一条 **immutable legacy 修订** 和一份
**冻结的切块计划**，让后续的 attempt / 有效结果指针有明确的归属。

两条硬规则：

1. **确定性 ID**：ID 由内容指纹推导，重复升级得到同一个 ID，不会重建。
2. **不伪造哈希**：原文取不到就存 NULL 并把 verified 置 0；宁缺勿假。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3

LEGACY_PARSER_VERSION = "legacy-v2"
LEGACY_PLANNER_VERSION = "legacy-chunk-builder-v2"
LEGACY_PLAN_CONFIG = {"source": "legacy-default"}


def hash_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def hash_text(text: str) -> str:
    return hash_bytes(text.encode("utf-8"))


def config_hash(config: dict) -> str:
    payload = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hash_bytes(payload)


def file_hash(path: str) -> tuple[str | None, int]:
    """返回 (sha256, verified)。取不到文件时返回 (None, 0)，不伪造。"""
    try:
        if not path or not os.path.isfile(path):
            return None, 0
        with open(path, "rb") as handle:
            return hash_bytes(handle.read()), 1
    except OSError:
        return None, 0


def structure_fingerprint(conn: sqlite3.Connection, book_id: str) -> str:
    """章节/段结构的指纹：哪些章、哪些段、各自占哪段区间。

    只看结构（不看书名、时间戳），所以同一份解析结果重复登记指纹一致。
    """
    parts: list[str] = []
    chapters = conn.execute(
        "SELECT id, chapter_index, title, start_offset, end_offset "
        "FROM chapters WHERE book_id = ? ORDER BY chapter_index",
        (book_id,),
    ).fetchall()
    for chapter in chapters:
        chapter_id = chapter[0]
        parts.append(
            f"c|{chapter[1]}|{chapter[2]}|{chapter[3]}|{chapter[4]}"
        )
        segments = conn.execute(
            "SELECT segment_index, type, start_offset, end_offset, para_index, span_index "
            "FROM segments WHERE chapter_id = ? ORDER BY segment_index",
            (chapter_id,),
        ).fetchall()
        for segment in segments:
            parts.append("s|" + "|".join(str(value) for value in segment))
    return hash_text("\n".join(parts))


def normalized_text_fingerprint(conn: sqlite3.Connection, book_id: str) -> str:
    """已解析文本的指纹：由库里的段文本拼出，不依赖原文件。"""
    rows = conn.execute(
        "SELECT s.text FROM segments s JOIN chapters c ON c.id = s.chapter_id "
        "WHERE c.book_id = ? ORDER BY c.chapter_index, s.segment_index",
        (book_id,),
    ).fetchall()
    return hash_text("\n".join(row[0] for row in rows))


def revision_id_for(book_id: str, fingerprint: str) -> str:
    return f"legacy:{book_id}:{fingerprint[:16]}"


def plan_id_for(book_id: str, revision_id: str, plan_hash: str) -> str:
    return f"plan:{book_id}:{plan_hash[:16]}"


def register_legacy_identity(conn: sqlite3.Connection, book_id: str) -> dict:
    """登记（或取回）一本书的 legacy 修订与冻结切块计划，并设为当前。"""
    fingerprint = structure_fingerprint(conn, book_id)
    revision_id = revision_id_for(book_id, fingerprint)
    text_fingerprint = normalized_text_fingerprint(conn, book_id)
    plan_hash = config_hash(LEGACY_PLAN_CONFIG)
    chunk_plan_id = plan_id_for(book_id, revision_id, plan_hash)

    char_count = conn.execute(
        "SELECT COALESCE(SUM(LENGTH(s.text)), 0) FROM segments s "
        "JOIN chapters c ON c.id = s.chapter_id WHERE c.book_id = ?",
        (book_id,),
    ).fetchone()[0]

    book_row = conn.execute(
        "SELECT filepath FROM books WHERE id = ?", (book_id,)
    ).fetchone()
    source_hash, verified = file_hash(book_row[0] if book_row else "")

    conn.execute(
        """INSERT OR IGNORE INTO text_revisions
           (revision_id, book_id, revision_kind, parser_version, source_hash,
            source_hash_verified, normalized_hash, char_count)
           VALUES (?, ?, 'legacy', ?, ?, ?, ?, ?)""",
        (
            revision_id,
            book_id,
            LEGACY_PARSER_VERSION,
            source_hash,
            verified,
            text_fingerprint,
            int(char_count),
        ),
    )
    conn.execute(
        """INSERT OR IGNORE INTO chunk_plans
           (chunk_plan_id, book_id, revision_id, planner_version, config_json, config_hash)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            chunk_plan_id,
            book_id,
            revision_id,
            LEGACY_PLANNER_VERSION,
            json.dumps(LEGACY_PLAN_CONFIG, sort_keys=True, ensure_ascii=False),
            plan_hash,
        ),
    )
    conn.execute(
        "UPDATE books SET current_revision_id = ?, current_chunk_plan_id = ? WHERE id = ?",
        (revision_id, chunk_plan_id, book_id),
    )
    return {
        "book_id": book_id,
        "revision_id": revision_id,
        "chunk_plan_id": chunk_plan_id,
        "structure_fingerprint": fingerprint,
        "source_hash": source_hash,
        "source_hash_verified": verified,
    }


def backfill_attempts(
    conn: sqlite3.Connection, book_id: str, revision_id: str, chunk_plan_id: str
) -> int:
    """把已有 analysis_results 登记成 attempt，并把最后一次作为有效结果。

    历史结果没有 job、没有输入指纹，这是事实：登记为 unattributed attempt，
    model/prompt 只有 analysis_versions 里真的写了才填。
    """
    rows = conn.execute(
        """SELECT r.id, r.chunk_id, r.result_json, r.status, r.confidence,
                  r.analysis_version_id, v.model_name, v.prompt_version, v.analyzer_version
           FROM analysis_results r
           LEFT JOIN analysis_versions v ON v.id = r.analysis_version_id
           WHERE r.book_id = ?
           ORDER BY r.id""",
        (book_id,),
    ).fetchall()
    created = 0
    attempt_by_chunk: dict[str, int] = {}
    for row in rows:
        _, chunk_id, result_json, status, confidence, _version_id, model, prompt, analyzer = row
        verdict = status if status in ("ok", "low_confidence") else "failed"
        error_code = None if status in ("ok", "low_confidence") else f"legacy-status:{status}"
        attempt_no = (
            conn.execute(
                """SELECT COALESCE(MAX(attempt_no), 0) FROM analysis_attempts
                   WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
                     AND chunk_id = ?""",
                (book_id, revision_id, chunk_plan_id, chunk_id),
            ).fetchone()[0]
            + 1
        )
        cursor = conn.execute(
            """INSERT INTO analysis_attempts
               (job_id, book_id, revision_id, chunk_plan_id, chunk_id, attempt_no,
                input_fingerprint, model_name, prompt_version, analyzer_version,
                candidate_json, verdict, error_code)
               VALUES (NULL, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)""",
            (
                book_id,
                revision_id,
                chunk_plan_id,
                chunk_id,
                attempt_no,
                model or "",
                prompt or "",
                analyzer or "",
                result_json or "{}",
                verdict,
                error_code,
            ),
        )
        created += 1
        attempt_by_chunk[chunk_id] = cursor.lastrowid
        # failed 的历史结果只登记为 attempt，不成为有效结果（有效指针代表「现在
        # 读到的就是它」，失败结果读不到任何东西）。
        if verdict in ("ok", "low_confidence"):
            conn.execute(
                """INSERT OR REPLACE INTO effective_chunk_results
                   (book_id, revision_id, chunk_plan_id, chunk_id, attempt_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (book_id, revision_id, chunk_plan_id, chunk_id, cursor.lastrowid),
            )
    return created
