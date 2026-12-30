# -*- coding: utf-8 -*-
"""SQLite 幂等迁移（参考文档 §20、§21）。

沿用 V1 ``_ensure_column`` 列守卫机制 + ``PRAGMA user_version`` 版本化。
- 新表：``CREATE TABLE IF NOT EXISTS``
- 新列：按列名守卫的 ``ALTER TABLE ADD COLUMN``
- 只增不改：V1 旧库（books/characters/voice_map/settings）原样保留

调用约定：在 ``CharacterStore.init_db()`` 完成 V1 建表/迁移后调用
``migrate(conn)``；本模块不依赖 character_store，可独立对任意连接执行。
"""
from __future__ import annotations

import sqlite3

CURRENT_VERSION = 13

# 依赖顺序：books → chapters → scenes → characters → segments →
# character_aliases → character_states → relationships → narrative_states →
# analysis_results → processing_history → memory_items → analysis_versions
_V2_TABLES = """
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS scenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE CASCADE,
    scene_index INTEGER NOT NULL DEFAULT 0,
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    location TEXT DEFAULT '',
    time_context TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    current_event TEXT DEFAULT '',
    emotional_context TEXT DEFAULT '',
    confidence REAL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    segment_index INTEGER NOT NULL DEFAULT 0,
    type TEXT NOT NULL DEFAULT 'narration',
    text TEXT NOT NULL DEFAULT '',
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    global_start INTEGER NOT NULL DEFAULT 0,
    global_end INTEGER NOT NULL DEFAULT 0,
    para_index INTEGER NOT NULL DEFAULT 0,
    span_index INTEGER NOT NULL DEFAULT 0,
    speaker_id INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    scene_id INTEGER REFERENCES scenes(id) ON DELETE SET NULL,
    speaker_source TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS character_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    alias_type TEXT DEFAULT 'nickname',
    confidence REAL DEFAULT 0.0,
    source TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS character_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    scene_id INTEGER REFERENCES scenes(id) ON DELETE SET NULL,
    state_type TEXT NOT NULL,
    state_value TEXT NOT NULL DEFAULT '',
    source_segment_id INTEGER DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS relationships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    character_a INTEGER,
    character_b INTEGER,
    relationship_type TEXT DEFAULT '',
    status TEXT DEFAULT '',
    confidence REAL DEFAULT 0.0,
    source_segment_id INTEGER DEFAULT NULL,
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS narrative_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL,
    current_scene_id INTEGER DEFAULT NULL,
    summary TEXT DEFAULT '',
    state_json TEXT DEFAULT '{}',
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS analysis_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL,
    analysis_version_id INTEGER REFERENCES analysis_versions(id) ON DELETE SET NULL,
    result_json TEXT DEFAULT '{}',
    status TEXT DEFAULT 'ok',
    confidence REAL DEFAULT 0.0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS processing_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT DEFAULT (datetime('now')),
    finished_at TEXT DEFAULT '',
    error_message TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS memory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    item_type TEXT DEFAULT 'fact',
    entity_id TEXT DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    priority INTEGER DEFAULT 0,
    last_used_chunk INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS analysis_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    version_name TEXT NOT NULL,
    model_name TEXT DEFAULT '',
    prompt_version TEXT DEFAULT '',
    analyzer_version TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    status TEXT DEFAULT 'running'
);

CREATE INDEX IF NOT EXISTS idx_chapters_book ON chapters(book_id);
CREATE INDEX IF NOT EXISTS idx_segments_chapter ON segments(chapter_id);
CREATE INDEX IF NOT EXISTS idx_segments_speaker ON segments(speaker_id);
CREATE INDEX IF NOT EXISTS idx_scenes_book ON scenes(book_id);
CREATE INDEX IF NOT EXISTS idx_results_book_chunk ON analysis_results(book_id, chunk_id);
CREATE INDEX IF NOT EXISTS idx_history_book_chunk ON processing_history(book_id, chunk_id);
CREATE INDEX IF NOT EXISTS idx_aliases_char ON character_aliases(character_id);
"""

# v3：场景↔角色关联（Scene.characters，参考文档 §12）。
# name 冗余保存 LLM 给出的原始称呼：该称呼可能尚未解析成 character_id
# （unresolved），但「谁在这个场景里」本身就是解析后续称呼的重要线索。
_SCENE_CHARACTERS_TABLE = """
CREATE TABLE IF NOT EXISTS scene_characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    character_id INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    name TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'llm'
);
CREATE INDEX IF NOT EXISTS idx_scene_characters_scene
    ON scene_characters(scene_id);
"""

# v4：legacy 身份、任务、尝试与有效结果指针（P1-02）。
# 旧库没有修订/计划/attempt 概念，这里只登记现有结构，不重解析文本。
_V4_TABLES = """
CREATE TABLE IF NOT EXISTS text_revisions (
    revision_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    revision_kind TEXT NOT NULL DEFAULT 'legacy',
    parser_version TEXT NOT NULL DEFAULT '',
    source_hash TEXT,
    source_hash_verified INTEGER NOT NULL DEFAULT 0,
    normalized_hash TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS chunk_plans (
    chunk_plan_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    planner_version TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    config_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE (book_id, revision_id, config_hash)
);

CREATE TABLE IF NOT EXISTS analysis_jobs (
    job_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    revision_id TEXT NOT NULL,
    chunk_plan_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'full',
    state TEXT NOT NULL DEFAULT 'queued',
    config_hash TEXT NOT NULL DEFAULT '',
    cancel_seq INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),
    finished_at TEXT,
    error_code TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS analysis_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    book_id TEXT NOT NULL,
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chunk_plan_id TEXT NOT NULL REFERENCES chunk_plans(chunk_plan_id) ON DELETE CASCADE,
    chunk_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL DEFAULT 1,
    input_fingerprint TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT '',
    analyzer_version TEXT NOT NULL DEFAULT '',
    candidate_json TEXT NOT NULL DEFAULT '{}',
    verdict TEXT NOT NULL DEFAULT 'failed',
    error_code TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE (book_id, revision_id, chunk_plan_id, chunk_id, attempt_no)
);

CREATE TABLE IF NOT EXISTS effective_chunk_results (
    book_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    chunk_plan_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    attempt_id INTEGER NOT NULL
        REFERENCES analysis_attempts(attempt_id) ON DELETE RESTRICT,
    published_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, revision_id, chunk_plan_id, chunk_id)
);

CREATE INDEX IF NOT EXISTS idx_attempts_lookup
    ON analysis_attempts(book_id, revision_id, chunk_plan_id, chunk_id);
CREATE INDEX IF NOT EXISTS idx_jobs_book ON analysis_jobs(book_id, state);
"""

# v5：人工覆盖独立保存（P1-04）。人工选择不再混在 AI 结果里，
# 清除时能恢复覆盖前的值，且每次变更递增 books.manual_revision。
_V5_TABLES = """
CREATE TABLE IF NOT EXISTS manual_overrides (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    value_json TEXT NOT NULL DEFAULT '{}',
    previous_json TEXT,
    revision INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'ui',
    updated_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, target_kind, target_id)
);
CREATE INDEX IF NOT EXISTS idx_manual_overrides_book
    ON manual_overrides(book_id, target_kind);
"""


# v7：规范修订的结构与人工数据映射（P2-02）。
# 结构按 revision 隔离：legacy 修订仍是 chapters/segments 的现状快照，规范修订
# 写自己的章/段/分段行，坐标是规范文本码点（P2-01）。映射结果与待确认排队
# 都落库，因为「不确定就保留原记录」必须可查询，而不是只在日志里说一句。
_V7_TABLES = """
CREATE TABLE IF NOT EXISTS revision_chapters (
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'chapter',
    title TEXT NOT NULL DEFAULT '',
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    lead TEXT NOT NULL DEFAULT '',
    tail TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (revision_id, chapter_index)
);

CREATE TABLE IF NOT EXISTS revision_paragraphs (
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL,
    para_index INTEGER NOT NULL,
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    separator TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (revision_id, chapter_index, para_index)
);

CREATE TABLE IF NOT EXISTS revision_segments (
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chapter_index INTEGER NOT NULL,
    para_index INTEGER NOT NULL,
    segment_index INTEGER NOT NULL,
    span_index INTEGER NOT NULL DEFAULT -1,
    segment_kind TEXT NOT NULL DEFAULT 'narration',
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (revision_id, chapter_index, para_index, segment_index)
);

CREATE INDEX IF NOT EXISTS idx_revision_segments_ref
    ON revision_segments(revision_id, chapter_index);

CREATE TABLE IF NOT EXISTS revision_mappings (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    from_revision_id TEXT NOT NULL,
    to_revision_id TEXT NOT NULL,
    stats_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, from_revision_id, to_revision_id)
);

CREATE TABLE IF NOT EXISTS revision_mapping_pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    from_revision_id TEXT NOT NULL,
    to_revision_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'segment',
    from_ref TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE (book_id, from_revision_id, to_revision_id, kind, from_ref)
);

CREATE TABLE IF NOT EXISTS manual_override_bindings (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chapter_index INTEGER,
    para_index INTEGER,
    span_index INTEGER,
    resolution TEXT NOT NULL DEFAULT 'pending',
    updated_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, target_kind, target_id, revision_id)
);

CREATE TABLE IF NOT EXISTS revision_progress (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    revision_id TEXT NOT NULL REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    chapter_index INTEGER,
    chunk_index INTEGER,
    source_position TEXT NOT NULL DEFAULT '',
    resolution TEXT NOT NULL DEFAULT 'pending',
    updated_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, revision_id)
);
"""


# v8：按章读取需要的两样东西（P2-03）。
# - revision_text：规范文本只在修订里存一份，章节视图按偏移切片，不再打开原 TXT。
# - revision_segment_map：旧坐标 → 规范坐标的已接受映射（整数列，便于按章 JOIN
#   取回 speaker_id，不用逐段查询）。仍不改写 legacy 结构与人工覆盖行。
# - books.reading_revision_id：读侧当前修订。与 current_revision_id（分析身份）
#   分开，避免读路径切换把在途分析的有效结果指错修订。
_V8_TABLES = """
CREATE TABLE IF NOT EXISTS revision_text (
    revision_id TEXT PRIMARY KEY
        REFERENCES text_revisions(revision_id) ON DELETE CASCADE,
    text TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS revision_segment_map (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    from_revision_id TEXT NOT NULL,
    to_revision_id TEXT NOT NULL,
    from_chapter INTEGER NOT NULL,
    from_para INTEGER NOT NULL,
    from_span INTEGER NOT NULL,
    to_chapter INTEGER NOT NULL,
    to_para INTEGER NOT NULL,
    to_span INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'exact',
    PRIMARY KEY (book_id, to_revision_id, from_chapter, from_para, from_span)
);

CREATE INDEX IF NOT EXISTS idx_revision_segment_map_to
    ON revision_segment_map(book_id, to_revision_id, to_chapter);
"""



# v11：重分析截断后的 stale 标记（P2-06）。
# 传播上限截断后，未重跑的后续块保留旧结果（仍可阅读），但不再作为新分析的
# 检索输入，也不允许按旧指纹复用。标记落库才能查询与逐块清除。
_V11_TABLES = """
CREATE TABLE IF NOT EXISTS stale_chunk_marks (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    revision_id TEXT NOT NULL,
    chunk_plan_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (book_id, revision_id, chunk_plan_id, chunk_id)
);
"""

# v12：语音合成编辑器 Studio 的独立项目（M1）。与阅读器/分析表完全独立，
# 只有 studio_* 表；项目/角色/行/生成历史/导出记录。
_V12_TABLES = """
CREATE TABLE IF NOT EXISTS studio_projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'script',
    settings_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_roles (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    voice_mode TEXT NOT NULL DEFAULT 'preset',
    driver_id TEXT NOT NULL DEFAULT 'mimo',
    voice_id TEXT NOT NULL DEFAULT '',
    voice_description TEXT NOT NULL DEFAULT '',
    sample_path TEXT NOT NULL DEFAULT '',
    sample_hash TEXT NOT NULL DEFAULT '',
    locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_lines (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'narration',
    text TEXT NOT NULL DEFAULT '',
    role_id TEXT REFERENCES studio_roles(id) ON DELETE SET NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    locked INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    audio_key TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_takes (
    id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL REFERENCES studio_lines(id) ON DELETE CASCADE,
    cache_key TEXT NOT NULL,
    audio_path TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    selected INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_exports (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
    format TEXT NOT NULL,
    path TEXT NOT NULL,
    timeline_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_studio_roles_project ON studio_roles(project_id);
CREATE INDEX IF NOT EXISTS idx_studio_lines_project ON studio_lines(project_id, idx);
CREATE INDEX IF NOT EXISTS idx_studio_takes_line ON studio_takes(line_id, created_at);
CREATE INDEX IF NOT EXISTS idx_studio_exports_project ON studio_exports(project_id, created_at);
"""

# v10：知识来源位置（P2-05）。
# 检索要按「章节/块进度」截断，但 characters/character_aliases/relationships/
# memory_items 原本都没有位置列。这里补来源，并从现有数据能确定的部分回填：
# 角色 = 首次说话的章；别名 = 所属角色的首次章；关系 = 证据段的章。
# memory_items 拿不到精确来源（legacy 无 chunk 归属），只回填 last_used_chunk，
# revision/plan/chunk_id 留空 —— 这类旧知识默认不进新分析的检索上下文。
_V10_COLUMNS: list[tuple[str, str, str]] = [
    ("characters", "first_seen_chapter", "ALTER TABLE characters ADD COLUMN first_seen_chapter INTEGER"),
    ("character_aliases", "first_seen_chapter", "ALTER TABLE character_aliases ADD COLUMN first_seen_chapter INTEGER"),
    ("relationships", "first_seen_chapter", "ALTER TABLE relationships ADD COLUMN first_seen_chapter INTEGER"),
    ("relationships", "source_revision_id", "ALTER TABLE relationships ADD COLUMN source_revision_id TEXT"),
    ("relationships", "source_chunk_plan_id", "ALTER TABLE relationships ADD COLUMN source_chunk_plan_id TEXT"),
    ("relationships", "source_attempt_id", "ALTER TABLE relationships ADD COLUMN source_attempt_id INTEGER"),
    ("memory_items", "source_chapter", "ALTER TABLE memory_items ADD COLUMN source_chapter INTEGER"),
    ("memory_items", "source_chunk_sequence", "ALTER TABLE memory_items ADD COLUMN source_chunk_sequence INTEGER"),
    ("memory_items", "source_chunk_id", "ALTER TABLE memory_items ADD COLUMN source_chunk_id TEXT"),
    ("memory_items", "source_revision_id", "ALTER TABLE memory_items ADD COLUMN source_revision_id TEXT"),
    ("memory_items", "source_chunk_plan_id", "ALTER TABLE memory_items ADD COLUMN source_chunk_plan_id TEXT"),
    ("memory_items", "source_attempt_id", "ALTER TABLE memory_items ADD COLUMN source_attempt_id INTEGER"),
]

_V10_BACKFILL = """
UPDATE characters SET first_seen_chapter = (
    SELECT MIN(c.chapter_index) FROM segments s
    JOIN chapters c ON c.id = s.chapter_id
    WHERE s.speaker_id = characters.id
)
WHERE first_seen_chapter IS NULL
  AND EXISTS (
    SELECT 1 FROM segments s WHERE s.speaker_id = characters.id
);

UPDATE character_aliases SET first_seen_chapter = (
    SELECT first_seen_chapter FROM characters
    WHERE characters.id = character_aliases.character_id
)
WHERE first_seen_chapter IS NULL;

UPDATE relationships SET first_seen_chapter = (
    SELECT c.chapter_index FROM segments s
    JOIN chapters c ON c.id = s.chapter_id
    WHERE s.id = relationships.source_segment_id
)
WHERE first_seen_chapter IS NULL AND source_segment_id IS NOT NULL;

UPDATE memory_items SET source_chunk_sequence = last_used_chunk
WHERE source_chunk_sequence IS NULL AND last_used_chunk > 0;
"""

# v9：attempt 记录本次请求的预算明细与估算/实测 token（P2-04）。
_ATTEMPT_COLUMNS: list[tuple[str, str, str]] = [
    (
        "analysis_attempts",
        "budget_json",
        "ALTER TABLE analysis_attempts ADD COLUMN budget_json TEXT NOT NULL DEFAULT ''",
    ),
]

_V8_COLUMNS: list[tuple[str, str, str]] = [
    (
        "books",
        "reading_revision_id",
        "ALTER TABLE books ADD COLUMN reading_revision_id TEXT DEFAULT NULL",
    ),
]

# v6：任务状态持久化需要进度与取消信息（P1-05）。工作线程句柄仍然只存在内存里。
_JOB_COLUMNS: list[tuple[str, str, str]] = [
    ("analysis_jobs", "current", "ALTER TABLE analysis_jobs ADD COLUMN current INTEGER NOT NULL DEFAULT 0"),
    ("analysis_jobs", "total", "ALTER TABLE analysis_jobs ADD COLUMN total INTEGER NOT NULL DEFAULT 0"),
    (
        "analysis_jobs",
        "message",
        "ALTER TABLE analysis_jobs ADD COLUMN message TEXT NOT NULL DEFAULT ''",
    ),
    (
        "analysis_jobs",
        "result_count",
        "ALTER TABLE analysis_jobs ADD COLUMN result_count INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "analysis_jobs",
        "segment_ids_json",
        "ALTER TABLE analysis_jobs ADD COLUMN segment_ids_json TEXT NOT NULL DEFAULT '[]'",
    ),
    (
        "analysis_jobs",
        "manual_revision",
        "ALTER TABLE analysis_jobs ADD COLUMN manual_revision INTEGER NOT NULL DEFAULT 0",
    ),
]

_MANUAL_COLUMNS: list[tuple[str, str, str]] = [
    (
        "books",
        "manual_revision",
        "ALTER TABLE books ADD COLUMN manual_revision INTEGER NOT NULL DEFAULT 0",
    ),
]

_IDENTITY_COLUMNS: list[tuple[str, str, str]] = [
    (
        "books",
        "current_revision_id",
        "ALTER TABLE books ADD COLUMN current_revision_id TEXT DEFAULT NULL",
    ),
    (
        "books",
        "current_chunk_plan_id",
        "ALTER TABLE books ADD COLUMN current_chunk_plan_id TEXT DEFAULT NULL",
    ),
]

# 新列：books / characters / voice_map（V1 表）
_COLUMN_ADDITIONS: list[tuple[str, str, str]] = [
    (
        "books",
        "current_analysis_version_id",
        "ALTER TABLE books ADD COLUMN current_analysis_version_id TEXT DEFAULT NULL",
    ),
    (
        "characters",
        "canonical_name",
        "ALTER TABLE characters ADD COLUMN canonical_name TEXT DEFAULT ''",
    ),
    (
        "characters",
        "first_seen",
        "ALTER TABLE characters ADD COLUMN first_seen TEXT DEFAULT ''",
    ),
    (
        "characters",
        "last_seen",
        "ALTER TABLE characters ADD COLUMN last_seen TEXT DEFAULT ''",
    ),
    (
        "characters",
        "appearance_count",
        "ALTER TABLE characters ADD COLUMN appearance_count INTEGER DEFAULT 0",
    ),
    (
        "characters",
        "status",
        "ALTER TABLE characters ADD COLUMN status TEXT DEFAULT 'active'",
    ),
    (
        "characters",
        "pinned",
        "ALTER TABLE characters ADD COLUMN pinned INTEGER DEFAULT 0",
    ),
    (
        "voice_map",
        "character_id",
        "ALTER TABLE voice_map ADD COLUMN character_id INTEGER DEFAULT NULL",
    ),
]


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str):
    if column not in _column_names(conn, table):
        conn.execute(ddl)


def migrate(conn: sqlite3.Connection) -> int:
    """幂等执行全部 V2 迁移，返回当前 schema 版本。

    前提：V1 表（books/characters/voice_map/settings）已由
    CharacterStore.init_db() 创建。可重复调用，无副作用。
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > CURRENT_VERSION:
        from storage.errors import SchemaVersionError

        raise SchemaVersionError(
            f"数据库 schema 版本 {version} 高于当前程序支持的 {CURRENT_VERSION}："
            "旧程序打开新库时拒绝迁移与写入；请升级程序，或按 ROLLBACK_RUNBOOK 回退到旧库。"
        )
    if version < 1:
        conn.executescript(_V2_TABLES)
        for table, column, ddl in _COLUMN_ADDITIONS:
            _ensure_column(conn, table, column, ddl)
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    if version < 2:
        # 人工指定角色：segments.speaker_source 标记归属来源（manual/''）
        _ensure_column(
            conn,
            "segments",
            "speaker_source",
            "ALTER TABLE segments ADD COLUMN speaker_source TEXT NOT NULL DEFAULT ''",
        )
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
    if version < 3:
        # 场景↔角色关联（§12 Scene.characters）：resolution 的
        # ResolutionContext.scene_characters 需要「当前场景在场人物」才能
        # 把「师兄 / 少年」这类称呼解析到正确的 Character ID。
        conn.executescript(_SCENE_CHARACTERS_TABLE)
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    if version < 4:
        _migrate_v4(conn)
    if version < 5:
        _migrate_v5(conn)
    if version < 6:
        _migrate_v6(conn)
    if version < 7:
        _migrate_v7(conn)
    if version < 8:
        _migrate_v8(conn)
    if version < 9:
        _migrate_v9(conn)
    if version < 10:
        _migrate_v10(conn)
    if version < 11:
        _migrate_v11(conn)
    if version < 12:
        _migrate_v12(conn)
    if version < 13:
        _migrate_v13(conn)
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _migrate_v6(conn: sqlite3.Connection) -> int:
    """任务表补进度/取消字段（P1-05）。"""
    for table, column, ddl in _JOB_COLUMNS:
        _ensure_column(conn, table, column, ddl)
    conn.execute("PRAGMA user_version = 6")
    conn.commit()


def _migrate_v7(conn: sqlite3.Connection) -> int:
    """规范修订结构、映射结果、待确认队列与人工覆盖绑定（P2-02）。"""
    conn.executescript(_V7_TABLES)
    conn.execute("PRAGMA user_version = 7")
    conn.commit()


def _migrate_v11(conn: sqlite3.Connection) -> int:
    """重分析截断后的 stale 标记（P2-06）。"""
    conn.executescript(_V11_TABLES)
    conn.execute("PRAGMA user_version = 11")
    conn.commit()


def _migrate_v12(conn: sqlite3.Connection) -> int:
    """语音合成编辑器 Studio 独立项目表（M1）。"""
    conn.executescript(_V12_TABLES)
    conn.execute("PRAGMA user_version = 12")
    conn.commit()


def _migrate_v13(conn: sqlite3.Connection) -> int:
    """Studio M2：角色来源（user/llm）与行角色归属来源（''/rule/manual/llm）。"""
    _ensure_column(
        conn,
        "studio_roles",
        "source",
        "ALTER TABLE studio_roles ADD COLUMN source TEXT NOT NULL DEFAULT 'user'",
    )
    _ensure_column(
        conn,
        "studio_lines",
        "role_source",
        "ALTER TABLE studio_lines ADD COLUMN role_source TEXT NOT NULL DEFAULT ''",
    )
    # 存量行：已有 role_id 的都是规则/历史人工绑定，统一视为 rule（不阻塞 LLM
    # 重新标注，rollback=-1 退回时保留列值）；无 role_id 保持空串。
    conn.execute(
        "UPDATE studio_lines SET role_source = 'rule' "
        "WHERE role_id IS NOT NULL AND role_source = ''"
    )
    conn.execute("PRAGMA user_version = 13")
    conn.commit()


def _migrate_v10(conn: sqlite3.Connection) -> int:
    """知识来源位置列 + 可确定的回填（P2-05）。"""
    for table, column, ddl in _V10_COLUMNS:
        _ensure_column(conn, table, column, ddl)
    conn.executescript(_V10_BACKFILL)
    conn.execute("PRAGMA user_version = 10")
    conn.commit()


def _migrate_v9(conn: sqlite3.Connection) -> int:
    """attempt 预算明细列（P2-04）。"""
    for table, column, ddl in _ATTEMPT_COLUMNS:
        _ensure_column(conn, table, column, ddl)
    conn.execute("PRAGMA user_version = 9")
    conn.commit()


def _migrate_v8(conn: sqlite3.Connection) -> int:
    """修订文本、已接受的段映射与读侧修订指针（P2-03）。"""
    conn.executescript(_V8_TABLES)
    for table, column, ddl in _V8_COLUMNS:
        _ensure_column(conn, table, column, ddl)
    conn.execute("PRAGMA user_version = 8")
    conn.commit()


def _migrate_v5(conn: sqlite3.Connection) -> int:
    """人工覆盖表 + 把旧的人工归属登记成覆盖行（来源记 legacy）。"""
    import json

    conn.executescript(_V5_TABLES)
    for table, column, ddl in _MANUAL_COLUMNS:
        _ensure_column(conn, table, column, ddl)

    rows = conn.execute(
        """SELECT c.book_id, c.chapter_index, s.para_index, s.span_index, s.speaker_id
           FROM segments s JOIN chapters c ON c.id = s.chapter_id
           WHERE s.speaker_source = 'manual'
           ORDER BY c.book_id, c.chapter_index, s.para_index, s.span_index"""
    ).fetchall()
    counters: dict[str, int] = {}
    for book_id, chapter_index, para_index, span_index, speaker_id in rows:
        revision = counters.get(book_id, 0) + 1
        counters[book_id] = revision
        target_id = f"ch{chapter_index}:p{para_index}:s{span_index}"
        conn.execute(
            """INSERT OR IGNORE INTO manual_overrides
               (book_id, target_kind, target_id, value_json, previous_json, revision, source)
               VALUES (?, 'segment_speaker', ?, ?, NULL, ?, 'legacy')""",
            (
                book_id,
                target_id,
                json.dumps({"character_id": speaker_id}, ensure_ascii=False),
                revision,
            ),
        )
    for book_id, revision in counters.items():
        conn.execute(
            "UPDATE books SET manual_revision = MAX(manual_revision, ?) WHERE id = ?",
            (revision, book_id),
        )
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    return 5


def _migrate_v4(conn: sqlite3.Connection) -> int:
    """登记 legacy 修订与冻结切块计划，并把旧结果迁成 attempt + 有效指针。

    幂等：ID 由内容指纹推导，重复执行不会新建行、不会改已有 ID。
    """
    from storage.identity import backfill_attempts, register_legacy_identity

    conn.executescript(_V4_TABLES)
    for table, column, ddl in _IDENTITY_COLUMNS:
        _ensure_column(conn, table, column, ddl)

    book_ids = [row[0] for row in conn.execute("SELECT id FROM books").fetchall()]
    for book_id in book_ids:
        identity = register_legacy_identity(conn, book_id)
        already = conn.execute(
            "SELECT 1 FROM analysis_attempts WHERE book_id = ? LIMIT 1", (book_id,)
        ).fetchone()
        if already:
            continue
        backfill_attempts(
            conn,
            book_id,
            identity["revision_id"],
            identity["chunk_plan_id"],
        )
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    return 4
