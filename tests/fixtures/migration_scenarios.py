# -*- coding: utf-8 -*-
"""P5-03 迁移副本演练的确定性种子。

两个场景，覆盖「最老的 V1 库」与「已经跑过一次重构、停在 v7 的库」：

- build_v1_multibook：只有 V1 表、user_version=0；三本书（其中一本源文件缺失）、
  人工音色、阅读进度、设置齐全；缺 migrate 才会加的列，走真实 init_db 补齐。
- build_v7_duplicates：冻结在 v7 的库；含重复对白、人工归属、人工覆盖行、
  待确认映射、旧分析结果与进度，用来验证 v8—v11 不会动这些数据。

所有构造器只写调用方给的临时目录，不触碰真实用户库。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3

from tests.fixtures.migration_helpers import freeze_migrations_at

V1_BOOKS = (
    # (id, title, position, file_exists)
    ("a-book", "甲书", "5,3", True),
    ("b-book", "乙书（源文件缺失）", "0,0", False),
    ("c-book", "丙书", "12,4", True),
)

V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    filepath TEXT NOT NULL,
    position TEXT DEFAULT '0,0',
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL,
    name TEXT NOT NULL,
    gender TEXT DEFAULT '未知',
    age_group TEXT DEFAULT '未知',
    personality TEXT DEFAULT '[]',
    role_type TEXT DEFAULT '未知',
    speaking_style TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    voice_id TEXT DEFAULT '',
    profile_json TEXT DEFAULT '{}',
    created_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS voice_map (
    book_id TEXT NOT NULL,
    speaker_name TEXT NOT NULL,
    voice_id TEXT NOT NULL,
    PRIMARY KEY (book_id, speaker_name),
    FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT DEFAULT '');
"""


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def build_v1_multibook(db_path: str) -> dict:
    """V1 库：三本书、人工音色、进度、设置；缺 migrate 与 init_db 才补的列。"""
    conn = sqlite3.connect(db_path)
    conn.executescript(V1_SCHEMA)
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('llm_model', 'legacy-model'),"
        " ('narrator_voice', 'zh-CN-XiaoxiaoNeural'), ('tts_driver', 'edge-tts')"
    )
    files: dict[str, str] = {}
    for book_id, title, position, exists in V1_BOOKS:
        path = os.path.join(os.path.dirname(db_path), f"{book_id}.txt")
        if exists:
            _write(path, f"{title}正文。" * 30)
            files[book_id] = path
        else:
            files[book_id] = path  # 故意不创建
        conn.execute(
            "INSERT INTO books(id, title, filepath, position) VALUES (?, ?, ?, ?)",
            (book_id, title, path, position),
        )
    conn.execute(
        "INSERT INTO characters(book_id, name, gender, role_type, voice_id) VALUES"
        " ('a-book', '李耀', '男', '主角', 'zh-CN-YunxiNeural'),"
        " ('a-book', '丁铃铛', '女', '配角', 'zh-CN-XiaoyiNeural'),"
        " ('b-book', '旧角色', '男', '配角', 'zh-CN-YunjianNeural')"
    )
    conn.execute(
        "INSERT INTO voice_map(book_id, speaker_name, voice_id) VALUES"
        " ('a-book', '李耀', 'zh-CN-YunxiNeural'),"
        " ('a-book', '_narrator_', 'zh-CN-XiaoxiaoNeural'),"
        " ('b-book', '旧角色', 'zh-CN-YunjianNeural')"
    )
    conn.commit()
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    return {
        "db": db_path,
        "user_version": version,
        "books": {book_id: position for book_id, _, position, _ in V1_BOOKS},
        "files": files,
        "missing_file_book": "b-book",
    }


def build_v7_duplicates(db_path: str) -> dict:
    """v7 库：重复对白、人工归属、人工覆盖、待确认映射、旧分析与进度。"""
    from character_engine.character_store import CharacterStore

    with freeze_migrations_at(7):
        store = CharacterStore(db_path)
        store.init_db()
    conn = store._connect()

    sample_path = os.path.join(os.path.dirname(db_path), "dup-book.txt")
    _write(sample_path, "「好。」「好。」「走。」" * 5)

    conn.execute(
        "INSERT INTO books(id, title, filepath, position, manual_revision)"
        " VALUES ('dup-book', '重复对白样本', ?, '3,2', 1)",
        (sample_path,),
    )
    conn.execute(
        "INSERT INTO characters(book_id, name, gender, role_type, voice_id) VALUES"
        " ('dup-book', '甲', '男', '主角', 'zh-CN-YunxiNeural'),"
        " ('dup-book', '乙', '女', '配角', 'zh-CN-XiaoyiNeural')"
    )
    ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM characters WHERE book_id = 'dup-book' ORDER BY id"
        )
    ]
    conn.execute(
        "INSERT INTO voice_map(book_id, speaker_name, voice_id) VALUES"
        " ('dup-book', '甲', 'zh-CN-YunxiNeural'),"
        " ('dup-book', '_narrator_', 'zh-CN-XiaoxiaoNeural')"
    )
    conn.execute(
        "INSERT INTO chapters(book_id, chapter_index, title, start_offset, end_offset)"
        " VALUES ('dup-book', 0, '第一章', 0, 100), ('dup-book', 1, '第二章', 100, 200)"
    )
    chapters = {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT chapter_index, id FROM chapters WHERE book_id = 'dup-book'"
        )
    }
    ch0, ch1 = chapters[0], chapters[1]
    rows = (
        # chapter_id, segment_index, type, text, start, end, para, span, speaker, source
        (ch0, 0, "narration", "夜色很深。", 0, 6, 0, 0, None, ""),
        (ch0, 1, "dialogue", "「好。」", 6, 10, 1, 0, ids[0], "manual"),
        (ch0, 2, "dialogue", "「好。」", 10, 14, 1, 1, None, ""),  # 重复文本、未归属
        (ch1, 3, "dialogue", "「走。」", 100, 104, 0, 0, ids[1], "ai"),
        (ch1, 4, "narration", "风停了。", 104, 108, 1, 0, None, ""),
    )
    conn.executemany(
        "INSERT INTO segments(chapter_id, segment_index, type, text, start_offset,"
        " end_offset, para_index, span_index, speaker_id, speaker_source)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.execute(
        "INSERT INTO manual_overrides(book_id, target_kind, target_id, value_json,"
        " previous_json, revision, source) VALUES ('dup-book', 'segment_speaker',"
        " 'ch0:p1:s0', ?, NULL, 1, 'ui')",
        (json.dumps({"character_id": ids[0]}, ensure_ascii=False),),
    )
    conn.execute(
        "INSERT INTO revision_mapping_pending(book_id, from_revision_id, to_revision_id,"
        " kind, from_ref, candidates_json, reason) VALUES ('dup-book',"
        " 'legacy:dup-book:seed', 'canonical:dup-book:1', 'segment', 'ch0:p1:s1',"
        " '[]', 'no-match')"
    )
    conn.execute(
        "INSERT INTO analysis_versions(book_id, version_name, model_name,"
        " prompt_version, analyzer_version, status) VALUES ('dup-book', 'old',"
        " 'fake-llm', 'p2', 'v2', 'completed')"
    )
    version_id = conn.execute(
        "SELECT id FROM analysis_versions WHERE book_id = 'dup-book'"
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO analysis_results(book_id, chunk_id, analysis_version_id,"
        " result_json, status, confidence) VALUES ('dup-book', 'ch0-p0-s0', ?, ?,"
        " 'ok', 0.9)",
        (version_id, json.dumps({"summary": "old"}, ensure_ascii=False)),
    )
    conn.execute(
        "INSERT INTO text_revisions(revision_id, book_id, revision_kind,"
        " parser_version, source_hash, source_hash_verified, normalized_hash,"
        " char_count) VALUES ('legacy:dup-book:seed', 'dup-book', 'legacy',"
        " 'legacy-v2', NULL, 0, 'seed', 0)"
    )
    conn.execute(
        "INSERT INTO chunk_plans(chunk_plan_id, book_id, revision_id,"
        " planner_version, config_json, config_hash) VALUES"
        " ('plan:dup-book:seed', 'dup-book', 'legacy:dup-book:seed',"
        " 'legacy-chunk-builder-v2', '{}', 'seed')"
    )
    conn.execute(
        "INSERT INTO analysis_attempts(book_id, revision_id, chunk_plan_id, chunk_id,"
        " model_name, verdict) VALUES ('dup-book', 'legacy:dup-book:seed',"
        " 'plan:dup-book:seed', 'ch0-p0-s0', 'fake-llm', 'ok')"
    )
    conn.commit()
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    store.close()
    return {
        "db": db_path,
        "user_version": version,
        "book": "dup-book",
        "duplicate_text": "「好。」",
        "manual_override": "ch0:p1:s0",
        "pending_ref": "ch0:p1:s1",
        "positions": {"dup-book": "3,2"},
    }


# 核对投影：只比较这些列，迁移新增的列不计入「用户数据改变」。
SNAPSHOT_SPEC: dict[str, dict[str, tuple[str, ...]]] = {
    "v1": {
        "books": ("id", "title", "filepath", "position"),
        "characters": ("id", "book_id", "name", "voice_id"),
        "voice_map": ("book_id", "speaker_name", "voice_id"),
        "settings": ("key", "value"),
    },
    "v7": {
        "books": ("id", "title", "filepath", "position", "manual_revision"),
        "characters": ("id", "book_id", "name", "voice_id"),
        "voice_map": ("book_id", "speaker_name", "voice_id"),
        "settings": ("key", "value"),
        "segments": (
            "id", "chapter_id", "segment_index", "type", "text",
            "speaker_id", "speaker_source",
        ),
        "manual_overrides": (
            "book_id", "target_kind", "target_id", "value_json", "revision", "source",
        ),
        "revision_mapping_pending": ("book_id", "kind", "from_ref", "reason"),
        "analysis_results": ("book_id", "chunk_id", "status", "confidence"),
        "analysis_versions": ("id", "book_id", "version_name", "status"),
        "analysis_attempts": ("book_id", "chunk_id", "verdict"),
    },
}


def snapshot(db_path: str, kind: str) -> dict:
    """按投影列计算每张表的行数与摘要（md5）。"""
    spec = SNAPSHOT_SPEC[kind]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        result = {}
        for table, columns in spec.items():
            rows = conn.execute(
                f"SELECT {', '.join(columns)} FROM {table}"
            ).fetchall()
            payload = sorted(
                json.dumps(dict(row), ensure_ascii=False, default=str) for row in rows
            )
            result[table] = {
                "count": len(rows),
                "digest": hashlib.md5("\n".join(payload).encode("utf-8")).hexdigest(),
            }
        return result
    finally:
        conn.close()


def legacy_revisions(db_path: str) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT revision_id, book_id, revision_kind, source_hash,"
                " source_hash_verified, char_count FROM text_revisions"
                " ORDER BY book_id"
            )
        ]
    finally:
        conn.close()


def unmapped(db_path: str) -> dict:
    """未映射清单：有对白但没有归属的段 + 待确认映射行。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        segments = []
        rows = conn.execute(
            "SELECT c.book_id, c.chapter_index, s.para_index, s.span_index, s.text"
            " FROM segments s JOIN chapters c ON c.id = s.chapter_id"
            " WHERE s.type = 'dialogue' AND s.speaker_id IS NULL"
            " ORDER BY c.book_id, c.chapter_index, s.para_index, s.span_index"
        ).fetchall()
        for row in rows:
            segments.append(
                {
                    "bookId": row["book_id"],
                    "chapterIndex": row["chapter_index"],
                    "paraIndex": row["para_index"],
                    "spanIndex": row["span_index"],
                    "text": row["text"],
                    "reason": "no_speaker",
                }
            )
        pending = []
        try:
            pending = [
                dict(row)
                for row in conn.execute(
                    "SELECT book_id, from_ref, reason FROM revision_mapping_pending"
                )
            ]
        except sqlite3.OperationalError:
            pending = []
        return {"segments": segments, "pending": pending}
    finally:
        conn.close()
