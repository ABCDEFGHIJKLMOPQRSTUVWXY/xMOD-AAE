# -*- coding: utf-8 -*-
"""规范修订登记与人工数据映射（P2-02）。

三件事：

1. 登记：规范解析结果按「解析器版本 + 规范文本指纹」推导确定性 revision_id，
   重复导入命中同一条修订，不重建、不产生第二条。legacy 修订只读不改。
2. 结构：章 / 段 / 段内分段写进 revision_chapters / revision_paragraphs /
   revision_segments，坐标是规范文本的码点区间（P2-01），与 revision_id 绑定。
3. 映射：把旧修订的分段、人工归属、阅读进度映射到新修订。匹配顺序是
   坐标 → 同段同文本；同章同文本只进待确认队列。任何一步出现多个候选就排队，
   绝不按文本哈希合并——重复对白被合并成一段正是要避免的错误。

本模块不改 legacy 修订内容，也不动 books.current_* 指针：把新修订设为当前是
P2-03 的职责。所有函数都在调用方的事务里执行，不自行 commit。
"""
from __future__ import annotations

import json
import sqlite3

from storage import identity
from text_processor import coordinates
from text_processor.canonical import Document

CANONICAL_KIND = "canonical"

STATUS_EXACT = "exact"
STATUS_MAPPED = "mapped"
STATUS_PENDING = "pending"


def revision_id_for(book_id: str, parser_version: str, normalized_hash: str) -> str:
    """确定性修订 ID：同一解析器 + 同一规范文本 → 永远同一个 ID。"""
    return f"canonical:{parser_version}:{book_id}:{normalized_hash[:16]}"


# ── 登记与结构 ──────────────────────────────────────────────────────


def find_or_create_revision(
    conn: sqlite3.Connection,
    book_id: str,
    document: Document,
    source_hash: str | None = None,
    source_verified: int = 0,
) -> dict:
    normalized_hash = document.fingerprint()
    revision_id = revision_id_for(book_id, document.parser_version, normalized_hash)
    existing = conn.execute(
        "SELECT revision_id FROM text_revisions WHERE revision_id = ?", (revision_id,)
    ).fetchone()
    if existing:
        return {
            "revision_id": revision_id,
            "created": False,
            "normalized_hash": normalized_hash,
            "char_count": document.char_count,
        }

    if source_hash is None:
        book = conn.execute(
            "SELECT filepath FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        source_hash, source_verified = identity.file_hash(book[0] if book else "")

    conn.execute(
        """INSERT INTO text_revisions
           (revision_id, book_id, revision_kind, parser_version, source_hash,
            source_hash_verified, normalized_hash, char_count)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            revision_id,
            book_id,
            CANONICAL_KIND,
            document.parser_version,
            source_hash,
            int(source_verified),
            normalized_hash,
            int(document.char_count),
        ),
    )
    return {
        "revision_id": revision_id,
        "created": True,
        "normalized_hash": normalized_hash,
        "char_count": document.char_count,
    }


def write_structure(conn: sqlite3.Connection, revision_id: str, document: Document) -> dict:
    """写入（或重写）修订结构。结构是派生数据，可安全重写。"""
    conn.execute("DELETE FROM revision_segments WHERE revision_id = ?", (revision_id,))
    conn.execute("DELETE FROM revision_paragraphs WHERE revision_id = ?", (revision_id,))
    conn.execute("DELETE FROM revision_chapters WHERE revision_id = ?", (revision_id,))
    conn.execute(
        """INSERT OR REPLACE INTO revision_text (revision_id, text, char_count)
           VALUES (?, ?, ?)""",
        (revision_id, document.text, int(document.char_count)),
    )

    paragraphs = 0
    segments = 0
    for section in document.sections:
        conn.execute(
            """INSERT INTO revision_chapters
               (revision_id, chapter_index, kind, title, start_offset, end_offset,
                lead, tail)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                revision_id,
                section.section_index,
                section.kind,
                section.title,
                section.span.start,
                section.span.end,
                section.lead,
                section.tail,
            ),
        )
        for paragraph in section.paragraphs:
            paragraphs += 1
            conn.execute(
                """INSERT INTO revision_paragraphs
                   (revision_id, chapter_index, para_index, start_offset, end_offset,
                    separator)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    revision_id,
                    section.section_index,
                    paragraph.para_index,
                    paragraph.span.start,
                    paragraph.span.end,
                    paragraph.separator,
                ),
            )
            dialogue_ordinal = 0
            for segment_index, segment in enumerate(paragraph.segments):
                segments += 1
                span_index = -1
                if segment.is_dialogue:
                    span_index = dialogue_ordinal
                    dialogue_ordinal += 1
                span = document.segment_span(paragraph, segment)
                conn.execute(
                    """INSERT INTO revision_segments
                       (revision_id, chapter_index, para_index, segment_index,
                        span_index, segment_kind, start_offset, end_offset, text)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        revision_id,
                        section.section_index,
                        paragraph.para_index,
                        segment_index,
                        span_index,
                        segment.kind,
                        span.start,
                        span.end,
                        document.text_of(span),
                    ),
                )
    return {
        "chapters": len(document.sections),
        "paragraphs": paragraphs,
        "segments": segments,
        "char_count": document.char_count,
    }


def structure_is_written(conn: sqlite3.Connection, revision_id: str) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) FROM revision_chapters WHERE revision_id = ?", (revision_id,)
    ).fetchone()
    return bool(row and row[0])


# ── 分段映射 ────────────────────────────────────────────────────────


def _legacy_segments(conn: sqlite3.Connection, book_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT s.id, c.chapter_index, s.para_index, s.span_index, s.type, s.text
           FROM segments s JOIN chapters c ON c.id = s.chapter_id
           WHERE c.book_id = ?
           ORDER BY c.chapter_index, s.segment_index""",
        (book_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _revision_segments(conn: sqlite3.Connection, revision_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT chapter_index, para_index, segment_index, span_index, segment_kind,
                  start_offset, end_offset, text
           FROM revision_segments WHERE revision_id = ?
           ORDER BY chapter_index, para_index, segment_index""",
        (revision_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _new_key(row: dict) -> tuple[int, int, int]:
    return (row["chapter_index"], row["para_index"], row["segment_index"])


def _ref(chapter_index: int, para_index: int, span_index: int) -> str:
    return coordinates.segment_id(chapter_index, para_index, span_index)


def _candidate_refs(rows: list[dict]) -> list[str]:
    return [_ref(row["chapter_index"], row["para_index"], row["span_index"]) for row in rows]


def map_segments(
    conn: sqlite3.Connection,
    book_id: str,
    from_revision_id: str,
    to_revision_id: str,
) -> dict:
    """旧结构 → 规范结构的段落分区映射。

    返回 lookup（对话分段坐标 → 结论，供人工覆盖绑定）与统计。待确认项写进
    revision_mapping_pending；不确定时宁可不映射，也不猜。
    """
    legacy = _legacy_segments(conn, book_id)
    current = _revision_segments(conn, to_revision_id)

    by_coord: dict[tuple[int, int, int], list[dict]] = {}
    by_para_text: dict[tuple[int, int, str], list[dict]] = {}
    by_chapter_text: dict[tuple[int, str], list[dict]] = {}
    for row in current:
        by_coord.setdefault(
            (row["chapter_index"], row["para_index"], row["span_index"]), []
        ).append(row)
        by_para_text.setdefault(
            (row["chapter_index"], row["para_index"], row["text"]), []
        ).append(row)
        by_chapter_text.setdefault((row["chapter_index"], row["text"]), []).append(row)

    used: set[tuple[int, int, int]] = set()
    stats = {STATUS_EXACT: 0, STATUS_MAPPED: 0, STATUS_PENDING: 0}
    lookup: dict[tuple[int, int, int], dict] = {}
    pending: list[dict] = []
    accepted: list[tuple] = []

    for row in legacy:
        coord = (row["chapter_index"], row["para_index"], row["span_index"])
        text = row["text"] or ""
        exact = [
            candidate
            for candidate in by_coord.get(coord, [])
            if (candidate["text"] or "") == text
        ]
        candidates = exact
        reason = ""
        if not candidates:
            candidates = by_para_text.get(
                (row["chapter_index"], row["para_index"], text), []
            )
            reason = "para_text"
        if not candidates:
            candidates = by_chapter_text.get((row["chapter_index"], text), [])
            reason = "chapter_text"

        free = [item for item in candidates if _new_key(item) not in used]
        target = None
        if reason == "" and len(free) == 1:
            target = free[0]
        elif reason == "para_text" and len(candidates) == 1:
            target = free[0]
        # 同章跨段的文本命中不自动映射：章内重复对白正是按文本合并会出错的场景。

        if target is not None:
            used.add(_new_key(target))

        if target is None:
            status = STATUS_PENDING
            if len(candidates) > 1:
                reason = "ambiguous"
            elif candidates and not free:
                reason = "already_mapped"
            elif not candidates:
                reason = "no_candidate"
            pending.append(
                {
                    "kind": "segment",
                    "from_ref": f"{_ref(*coord)}|{row['id']}",
                    "candidates": _candidate_refs(candidates),
                    "reason": reason,
                }
            )
        elif exact:
            status = STATUS_EXACT
        else:
            status = STATUS_MAPPED

        stats[status] += 1
        if row["span_index"] >= 0 and target is not None:
            accepted.append(
                (
                    book_id,
                    from_revision_id,
                    to_revision_id,
                    row["chapter_index"],
                    row["para_index"],
                    row["span_index"],
                    target["chapter_index"],
                    target["para_index"],
                    target["span_index"],
                    status,
                )
            )
        if row["span_index"] >= 0:
            lookup.setdefault(
                (row["chapter_index"], row["para_index"], row["span_index"]),
                {
                    "status": status,
                    "target": (
                        (
                            target["chapter_index"],
                            target["para_index"],
                            target["span_index"],
                        )
                        if target is not None
                        else None
                    ),
                    "candidates": _candidate_refs(candidates),
                    "reason": "" if target is not None else reason,
                },
            )

    conn.execute(
        """INSERT OR REPLACE INTO revision_mappings
           (book_id, from_revision_id, to_revision_id, stats_json)
           VALUES (?, ?, ?, ?)""",
        (book_id, from_revision_id, to_revision_id, json.dumps(stats, sort_keys=True)),
    )
    conn.execute(
        """DELETE FROM revision_mapping_pending
           WHERE book_id = ? AND from_revision_id = ? AND to_revision_id = ?
             AND kind = 'segment'""",
        (book_id, from_revision_id, to_revision_id),
    )
    for item in pending:
        _insert_pending(conn, book_id, from_revision_id, to_revision_id, item)

    conn.execute(
        """DELETE FROM revision_segment_map
           WHERE book_id = ? AND to_revision_id = ?""",
        (book_id, to_revision_id),
    )
    conn.executemany(
        """INSERT OR REPLACE INTO revision_segment_map
           (book_id, from_revision_id, to_revision_id, from_chapter, from_para,
            from_span, to_chapter, to_para, to_span, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        accepted,
    )

    return {
        "from_revision_id": from_revision_id,
        "to_revision_id": to_revision_id,
        "stats": stats,
        "lookup": lookup,
        "pending": len(pending),
    }


# ── 人工覆盖与进度 ──────────────────────────────────────────────────


def bind_manual_overrides(
    conn: sqlite3.Connection,
    book_id: str,
    from_revision_id: str,
    to_revision_id: str,
    lookup: dict,
) -> dict:
    """把人工归属绑定到新修订的坐标。原覆盖行只读：不删除、不改写。"""
    conn.execute(
        """DELETE FROM revision_mapping_pending
           WHERE book_id = ? AND from_revision_id = ? AND to_revision_id = ?
             AND kind = 'override'""",
        (book_id, from_revision_id, to_revision_id),
    )
    rows = conn.execute(
        "SELECT target_kind, target_id FROM manual_overrides WHERE book_id = ?",
        (book_id,),
    ).fetchall()
    bound = 0
    pending = 0
    for row in rows:
        if row["target_kind"] != "segment_speaker":
            # 角色音色等按 character_id 定位，与文本坐标无关。
            continue
        try:
            chapter_index, para_index, span_index = coordinates.parse_segment_id(
                row["target_id"]
            )
        except ValueError:
            continue
        entry = lookup.get((chapter_index, para_index, span_index))
        if entry is None:
            resolution = STATUS_PENDING
            target = None
            reason = "segment_not_found"
            candidates: list[str] = []
        else:
            resolution = entry["status"]
            target = entry["target"]
            reason = entry["reason"]
            candidates = entry["candidates"]
        conn.execute(
            """INSERT OR REPLACE INTO manual_override_bindings
               (book_id, target_kind, target_id, revision_id, chapter_index,
                para_index, span_index, resolution)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                book_id,
                row["target_kind"],
                row["target_id"],
                to_revision_id,
                target[0] if target else None,
                target[1] if target else None,
                target[2] if target else None,
                resolution,
            ),
        )
        bound += 1
        if resolution == STATUS_PENDING:
            pending += 1
            _insert_pending(
                conn,
                book_id,
                from_revision_id,
                to_revision_id,
                {
                    "kind": "override",
                    "from_ref": row["target_id"],
                    "candidates": candidates,
                    "reason": reason or "segment_not_mapped",
                },
            )
    return {"bound": bound, "pending": pending}


def map_progress(
    conn: sqlite3.Connection,
    book_id: str,
    from_revision_id: str,
    to_revision_id: str,
) -> dict:
    """阅读进度按章节标题映射。章内 chunk 号只能保留，不保证等价。"""
    row = conn.execute("SELECT position FROM books WHERE id = ?", (book_id,)).fetchone()
    source = (row[0] if row and row[0] else "0,0") or "0,0"
    try:
        chapter_index, chunk_index = [int(part) for part in source.split(",")[:2]]
    except (TypeError, ValueError):
        chapter_index, chunk_index = 0, 0

    legacy_chapter = conn.execute(
        "SELECT title FROM chapters WHERE book_id = ? AND chapter_index = ?",
        (book_id, chapter_index),
    ).fetchone()
    candidates: list[dict] = []
    if legacy_chapter is not None:
        candidates = [
            dict(item)
            for item in conn.execute(
                """SELECT chapter_index, title FROM revision_chapters
                   WHERE revision_id = ? AND title = ?""",
                (to_revision_id, legacy_chapter["title"]),
            ).fetchall()
        ]

    if len(candidates) == 1:
        resolution = STATUS_EXACT
        target_chapter = candidates[0]["chapter_index"]
    else:
        resolution = STATUS_PENDING
        target_chapter = None
        _insert_pending(
            conn,
            book_id,
            from_revision_id,
            to_revision_id,
            {
                "kind": "progress",
                "from_ref": source,
                "candidates": [str(item["chapter_index"]) for item in candidates],
                "reason": "ambiguous" if candidates else "no_candidate",
            },
        )

    conn.execute(
        """INSERT OR REPLACE INTO revision_progress
           (book_id, revision_id, chapter_index, chunk_index, source_position,
            resolution)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (book_id, to_revision_id, target_chapter, chunk_index, source, resolution),
    )
    return {
        "chapter_index": target_chapter,
        "chunk_index": chunk_index,
        "resolution": resolution,
    }


def _insert_pending(
    conn: sqlite3.Connection,
    book_id: str,
    from_revision_id: str,
    to_revision_id: str,
    item: dict,
) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO revision_mapping_pending
           (book_id, from_revision_id, to_revision_id, kind, from_ref,
            candidates_json, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            book_id,
            from_revision_id,
            to_revision_id,
            item["kind"],
            item["from_ref"],
            json.dumps(item["candidates"], ensure_ascii=False),
            item["reason"],
        ),
    )


# ── 编排与查询 ──────────────────────────────────────────────────────


def sync_canonical_revision(
    conn: sqlite3.Connection,
    book_id: str,
    document: Document,
    source_hash: str | None = None,
    source_verified: int = 0,
) -> dict:
    """登记规范修订（含结构与映射）。幂等：重复导入不重建修订。"""
    record = find_or_create_revision(
        conn, book_id, document, source_hash=source_hash, source_verified=source_verified
    )
    revision_id = record["revision_id"]

    if record["created"] or not structure_is_written(conn, revision_id):
        record["structure"] = write_structure(conn, revision_id, document)
        record["structure_written"] = True
    else:
        record["structure_written"] = False

    conn.execute(
        "UPDATE books SET reading_revision_id = ? WHERE id = ?",
        (revision_id, book_id),
    )

    legacy_revision_id = _latest_legacy_revision(conn, book_id)
    mapping = {"stats": {}, "pending": 0, "lookup": {}}
    bindings = {"bound": 0, "pending": 0}
    progress = {"resolution": "skipped"}
    if legacy_revision_id and legacy_revision_id != revision_id:
        mapping = map_segments(conn, book_id, legacy_revision_id, revision_id)
        bindings = bind_manual_overrides(
            conn, book_id, legacy_revision_id, revision_id, mapping["lookup"]
        )
        progress = map_progress(conn, book_id, legacy_revision_id, revision_id)

    return {
        "revision_id": revision_id,
        "created": record["created"],
        "structure_written": record["structure_written"],
        "structure": record.get("structure"),
        "from_revision_id": legacy_revision_id,
        "mapping": {key: value for key, value in mapping.items() if key != "lookup"},
        "bindings": bindings,
        "progress": progress,
    }


def _latest_legacy_revision(conn: sqlite3.Connection, book_id: str) -> str | None:
    row = conn.execute(
        """SELECT revision_id FROM text_revisions
           WHERE book_id = ? AND revision_kind = 'legacy'
           ORDER BY created_at DESC, rowid DESC LIMIT 1""",
        (book_id,),
    ).fetchone()
    return row[0] if row else None


# ── 查询（P2-03 按章读取复用）──────────────────────────────────────


def ensure_chunk_plan(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    config: dict,
    planner_version: str = "planner-v1",
) -> dict:
    """登记（或取回）一份切块计划；同配置同一个 plan_id，改配置即新计划。"""
    config_hash = identity.config_hash(config)
    chunk_plan_id = identity.plan_id_for(book_id, revision_id, config_hash)
    existing = conn.execute(
        "SELECT chunk_plan_id FROM chunk_plans WHERE chunk_plan_id = ?",
        (chunk_plan_id,),
    ).fetchone()
    if existing:
        return {
            "chunk_plan_id": chunk_plan_id,
            "created": False,
            "config_hash": config_hash,
        }
    conn.execute(
        """INSERT OR IGNORE INTO chunk_plans
           (chunk_plan_id, book_id, revision_id, planner_version, config_json,
            config_hash)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            chunk_plan_id,
            book_id,
            revision_id,
            planner_version,
            json.dumps(config, sort_keys=True, ensure_ascii=False),
            config_hash,
        ),
    )
    return {"chunk_plan_id": chunk_plan_id, "created": True, "config_hash": config_hash}


def mark_stale_chunks(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
    chunk_ids: list[str],
    reason: str,
) -> int:
    """标记「旧结果仍在但不能再当输入」的块（重分析传播被截断时）。"""
    marked = 0
    for chunk_id in chunk_ids:
        conn.execute(
            """INSERT OR REPLACE INTO stale_chunk_marks
               (book_id, revision_id, chunk_plan_id, chunk_id, reason)
               VALUES (?, ?, ?, ?, ?)""",
            (book_id, revision_id, chunk_plan_id, chunk_id, reason),
        )
        marked += 1
    return marked


def clear_stale_chunk(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
    chunk_id: str,
) -> None:
    """块被重新发布后，它的 stale 标记随之消失。"""
    conn.execute(
        """DELETE FROM stale_chunk_marks
           WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
             AND chunk_id = ?""",
        (book_id, revision_id, chunk_plan_id, chunk_id),
    )


def clear_stale_chunks(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
    chunk_ids: list[str],
) -> int:
    """批量清除 stale 标记（重分析证明下游输入未变时，P6-01）。"""
    cleared = 0
    for chunk_id in chunk_ids:
        conn.execute(
            """DELETE FROM stale_chunk_marks
               WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
                 AND chunk_id = ?""",
            (book_id, revision_id, chunk_plan_id, chunk_id),
        )
        cleared += 1
    return cleared


def list_stale_chunks(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    chunk_plan_id: str,
) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM stale_chunk_marks
               WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
               ORDER BY chunk_id""",
            (book_id, revision_id, chunk_plan_id),
        ).fetchall()
    ]


def list_chapters(conn: sqlite3.Connection, revision_id: str) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM revision_chapters WHERE revision_id = ?
               ORDER BY chapter_index""",
            (revision_id,),
        ).fetchall()
    ]


def get_chapter(
    conn: sqlite3.Connection, revision_id: str, chapter_index: int
) -> dict | None:
    chapter = conn.execute(
        """SELECT * FROM revision_chapters
           WHERE revision_id = ? AND chapter_index = ?""",
        (revision_id, chapter_index),
    ).fetchone()
    if chapter is None:
        return None
    paragraphs = [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM revision_paragraphs
               WHERE revision_id = ? AND chapter_index = ?
               ORDER BY para_index""",
            (revision_id, chapter_index),
        ).fetchall()
    ]
    segments = [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM revision_segments
               WHERE revision_id = ? AND chapter_index = ?
               ORDER BY para_index, segment_index""",
            (revision_id, chapter_index),
        ).fetchall()
    ]
    return {"chapter": dict(chapter), "paragraphs": paragraphs, "segments": segments}


def get_text(conn: sqlite3.Connection, revision_id: str) -> str | None:
    row = conn.execute(
        "SELECT text FROM revision_text WHERE revision_id = ?", (revision_id,)
    ).fetchone()
    return row[0] if row else None


def get_reading_revision(conn: sqlite3.Connection, book_id: str) -> dict | None:
    """读侧修订：优先 reading_revision_id，回退 current_revision_id。"""
    row = conn.execute(
        """SELECT COALESCE(b.reading_revision_id, b.current_revision_id) AS revision_id
           FROM books b WHERE b.id = ?""",
        (book_id,),
    ).fetchone()
    if not row or not row["revision_id"]:
        return None
    revision = conn.execute(
        "SELECT * FROM text_revisions WHERE revision_id = ?", (row["revision_id"],)
    ).fetchone()
    return dict(revision) if revision else None


def load_speaker_map(
    conn: sqlite3.Connection,
    book_id: str,
    revision_id: str,
    chapter_index: int,
) -> dict[tuple[int, int], dict]:
    """规范修订里本章的对话归属：{(para, span): {character_id, source}}。

    先取映射成功的 AI 归属，再用人工覆盖绑定覆盖（人工优先，P1-04）。
    只查本章，不扫全书。
    """
    result: dict[tuple[int, int], dict] = {}
    rows = conn.execute(
        """SELECT m.to_para, m.to_span, s.speaker_id, s.speaker_source
           FROM revision_segment_map m
           JOIN chapters c ON c.book_id = m.book_id AND c.chapter_index = m.from_chapter
           JOIN segments s ON s.chapter_id = c.id
                AND s.para_index = m.from_para AND s.span_index = m.from_span
           WHERE m.book_id = ? AND m.to_revision_id = ? AND m.to_chapter = ?
             AND s.speaker_id IS NOT NULL""",
        (book_id, revision_id, chapter_index),
    ).fetchall()
    for row in rows:
        result[(row["to_para"], row["to_span"])] = {
            "character_id": row["speaker_id"],
            "source": row["speaker_source"] or "ai",
        }

    manual = conn.execute(
        """SELECT b.para_index, b.span_index, o.value_json
           FROM manual_override_bindings b
           JOIN manual_overrides o
             ON o.book_id = b.book_id AND o.target_kind = b.target_kind
            AND o.target_id = b.target_id
           WHERE b.book_id = ? AND b.revision_id = ? AND b.chapter_index = ?
             AND b.resolution IN ('exact', 'mapped')""",
        (book_id, revision_id, chapter_index),
    ).fetchall()
    for row in manual:
        value = json.loads(row["value_json"] or "{}")
        character_id = value.get("character_id")
        if character_id is None:
            continue
        result[(row["para_index"], row["span_index"])] = {
            "character_id": int(character_id),
            "source": "manual",
        }
    return result


def list_pending(
    conn: sqlite3.Connection, book_id: str, to_revision_id: str | None = None
) -> list[dict]:
    if to_revision_id:
        rows = conn.execute(
            """SELECT * FROM revision_mapping_pending
               WHERE book_id = ? AND to_revision_id = ? ORDER BY id""",
            (book_id, to_revision_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM revision_mapping_pending WHERE book_id = ? ORDER BY id",
            (book_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_override_bindings(
    conn: sqlite3.Connection, book_id: str, revision_id: str
) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM manual_override_bindings
               WHERE book_id = ? AND revision_id = ? ORDER BY target_id""",
            (book_id, revision_id),
        ).fetchall()
    ]
