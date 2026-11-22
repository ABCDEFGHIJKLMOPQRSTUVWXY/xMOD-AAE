# -*- coding: utf-8 -*-
"""P0-04 迁移种子与升级中断演练。

三个确定性构造器，全程只用临时目录，不发起网络请求：

- build_seed_database：当前 schema（CURRENT_VERSION）的「已有用户数据」库 ——
  人工归属、角色音色、阅读进度、旧分析结果、活跃 WAL 全都在位，用于备份/恢复
  演练。
- build_legacy_database：只有 V1 表、user_version=0 的旧库，用于升级路径与
  中断重入演练。
- run_migration_drill：在旧库上按选定的 PRAGMA user_version 语句注入进程
  中断，再验证真实 migrate() 能安全重入且用户数据不变。

WAL 相关设计：为了让「复制主库文件」这条捷径明确失败，种子在关闭自动
checkpoint 的连接上再写一条哨兵行（WAL_SENTINEL_KEY），该行只存在于
store.db-wal 里。任何读得到哨兵行的备份才算包含了活跃 WAL。
"""
from __future__ import annotations

import os
import sqlite3

WAL_SENTINEL_KEY = "p0_wal_sentinel"
WAL_SENTINEL_VALUE = "committed-into-wal"

# 只对比这些表判断升级/恢复有没有动用户数据；V2 表是新迁移产物，
# 在旧库里本来就不存在。
LEGACY_USER_TABLES: tuple[str, ...] = ("books", "characters", "voice_map", "settings")

LEGACY_BOOK_ID = "legacy-book"


def _dialogue_segment_with_speaker(repo, book_id: str) -> dict | None:
    for chapter in repo.get_chapters(book_id):
        for segment in repo.get_segments_by_chapter(chapter["id"]):
            if segment["type"] == "dialogue" and segment["speaker_id"]:
                return segment
    return None


def build_seed_database(db_path: str, directory: str) -> dict:
    """建当前 schema 的种子库，返回上下文（含保持 WAL 活跃的连接）。"""
    from analysis_pipeline.models import AnalysisResult, MemoryItem, NarrativeState
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    ctx = seed_analyzed_store(db_path, directory)
    repo = ctx["repo"]
    store = ctx["store"]

    # 1) 人工归属：第 0 章首条有归属的对白改标记为 manual
    manual: dict = {}
    segment = _dialogue_segment_with_speaker(repo, BOOK_ID)
    if segment is not None:
        repo.update_segment_attribution(
            segment["id"], segment["speaker_id"], source="manual"
        )
        manual = {
            "segment_id": segment["id"],
            "speaker_id": segment["speaker_id"],
            "text": segment["text"],
        }

    # 1b) 场景 + 在场角色（含 character_id 回填），让备份/核对覆盖 scene 外键
    from analysis_pipeline.models import SceneInfo

    first_chapter = repo.get_chapters(BOOK_ID)[0]
    scene_id = repo.save_scene(
        SceneInfo(
            book_id=BOOK_ID,
            chapter_id=first_chapter["id"],
            chapter_index=0,
            scene_index=0,
            start_offset=0,
            end_offset=200,
            location="山门",
            summary="种子：场景",
            confidence=0.7,
        )
    )
    repo.replace_scene_characters(scene_id, ["李耀", "丁铃铛"])
    repo.link_scene_characters(scene_id, BOOK_ID)

    # 2) 阅读进度：模拟读到第 5 章第 3 句
    store.update_position(BOOK_ID, 5, 3)

    # 3) 旧分析：版本 -> 结果（ok / low_confidence）-> 叙事状态 -> 加工历史
    version_id = repo.create_analysis_version(
        BOOK_ID,
        "p0-seed-old-analysis",
        model_name="fake-llm",
        prompt_version="p0",
        analyzer_version="v2",
    )
    repo.set_version_status(version_id, "completed")
    repo.set_book_current_version(BOOK_ID, version_id)

    ok_chunk = "ch0000-p000-s001"
    repo.save_analysis_result(
        BOOK_ID,
        ok_chunk,
        AnalysisResult(chunk_id=ok_chunk, block_summary="种子：旧分析结果"),
        status="ok",
        confidence=0.92,
        version_id=version_id,
    )
    low_chunk = "ch0000-p001-s001"
    repo.save_analysis_result(
        BOOK_ID,
        low_chunk,
        AnalysisResult(chunk_id=low_chunk, block_summary="种子：低置信度结果"),
        status="low_confidence",
        confidence=0.31,
        version_id=version_id,
    )
    repo.save_narrative_state(
        BOOK_ID,
        ok_chunk,
        NarrativeState(current_chapter=0, recent_summary="种子：可人工核对的叙述状态"),
    )
    history_id = repo.start_stage(BOOK_ID, ok_chunk, "analyze")
    repo.finish_stage(history_id, "done")

    # 4) 关系 / 角色状态 / 长期记忆
    character_ids = [c["id"] for c in repo.list_characters(BOOK_ID)]
    if len(character_ids) >= 2:
        repo.save_relationship(
            BOOK_ID, character_ids[0], character_ids[1], "同门", "active", 0.8, None
        )
        repo.upsert_character_state(character_ids[0], None, "emotion", "平静", None)
    repo.upsert_memory_item(
        MemoryItem(
            book_id=BOOK_ID,
            item_type="fact",
            content="种子：已确认事实",
            priority=5,
            status="active",
        )
    )

    # 5) 活跃 WAL：关掉自动 checkpoint 后写哨兵行，它不会落到主库文件里
    wal_conn = sqlite3.connect(db_path)
    wal_conn.row_factory = sqlite3.Row
    wal_conn.execute("PRAGMA wal_autocheckpoint=0")
    wal_conn.execute(
        "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
        (WAL_SENTINEL_KEY, WAL_SENTINEL_VALUE),
    )
    wal_conn.commit()

    wal_path = db_path + "-wal"
    ctx.update(
        {
            "manual": manual,
            "position": store.get_position(BOOK_ID),
            "analysis_version_id": version_id,
            "wal_conn": wal_conn,
            "wal_bytes": os.path.getsize(wal_path) if os.path.exists(wal_path) else 0,
        }
    )
    return ctx


def release(ctx: dict) -> None:
    """关闭种子库持有的连接（关闭最后一个连接会 checkpoint 并清空 -wal）。"""
    for key in ("wal_conn", "repo", "store"):
        holder = ctx.get(key)
        if holder is None:
            continue
        closer = getattr(holder, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass


def build_legacy_database(db_path: str) -> dict:
    """建只有 V1 表、user_version=0 的旧库，写入最小用户数据。"""
    from unittest import mock

    import storage.migrations as migrations
    from character_engine.character_store import CharacterStore

    with mock.patch.object(migrations, "migrate", lambda conn: 0):
        store = CharacterStore(db_path)
        store.init_db()

    conn = store._connect()
    conn.execute(
        "INSERT INTO books(id, title, filepath) VALUES (?, ?, ?)",
        (
            LEGACY_BOOK_ID,
            "旧库样本",
            os.path.join(os.path.dirname(db_path), "legacy.txt"),
        ),
    )
    conn.execute(
        "INSERT INTO characters(book_id, name, voice_id) VALUES (?, ?, ?)",
        (LEGACY_BOOK_ID, "旧角色", "zh-CN-YunxiNeural"),
    )
    conn.execute(
        "INSERT INTO voice_map(book_id, speaker_name, voice_id) VALUES (?, ?, ?)",
        (LEGACY_BOOK_ID, "旧角色", "zh-CN-YunxiNeural"),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?)", ("llm_model", "legacy-model")
    )
    conn.commit()
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    return {"db_path": db_path, "store": store, "user_version": version}


class FaultyConnection:
    """在指定 SQL 语句处抛错，模拟升级过程中进程被中断。"""

    def __init__(self, conn: sqlite3.Connection, needle: str):
        self._conn = conn
        self._needle = needle
        self.triggered = False

    def execute(self, sql, *args, **kwargs):
        if self._needle in sql:
            self.triggered = True
            raise RuntimeError(f"injected-interrupt: {self._needle}")
        return self._conn.execute(sql, *args, **kwargs)

    def executescript(self, sql):
        return self._conn.executescript(sql)

    def commit(self):
        return self._conn.commit()

    def __getattr__(self, name):
        return getattr(self._conn, name)


# 升级会往这些表里加列，因此核对只投影固定列：迁移加列不算改动用户数据。
_LEGACY_COLUMNS: dict[str, tuple[str, ...]] = {
    "books": ("id", "title", "filepath", "position"),
    "characters": ("id", "book_id", "name", "voice_id"),
    "voice_map": ("book_id", "speaker_name", "voice_id"),
    "settings": ("key", "value"),
}


def _legacy_digest(path: str) -> str:
    import hashlib
    import json

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        parts: list[str] = []
        for table in LEGACY_USER_TABLES:
            columns = ", ".join(_LEGACY_COLUMNS[table])
            rows = conn.execute(f"SELECT {columns} FROM {table}").fetchall()
            payload = sorted(
                json.dumps(list(r), ensure_ascii=False, default=str) for r in rows
            )
            digest = hashlib.md5("\n".join(payload).encode("utf-8")).hexdigest()
            parts.append(f"{table}:{len(rows)}:{digest}")
        return "|".join(parts)
    finally:
        conn.close()


def run_migration_drill(db_path: str, fault_sql: str = "PRAGMA user_version = 1") -> dict:
    """在旧库上注入一次升级中断，然后验证可安全重入。"""
    from storage.backup import check_database
    from storage.migrations import CURRENT_VERSION, migrate

    before = _legacy_digest(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    faulty = FaultyConnection(conn, fault_sql)
    interrupted = False
    error = ""
    try:
        migrate(faulty)
    except RuntimeError as exc:
        interrupted = True
        error = str(exc)
    version_after_interrupt = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()

    # 重入：用真实连接再跑一次迁移，应当补齐到 CURRENT_VERSION
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        final_version = migrate(conn)
    finally:
        conn.close()

    after = _legacy_digest(db_path)
    check = check_database(db_path)
    return {
        "db": os.path.abspath(db_path),
        "fault_sql": fault_sql,
        "interrupted": interrupted,
        "error": error,
        "user_version_after_interrupt": version_after_interrupt,
        "final_version": final_version,
        "target_version": CURRENT_VERSION,
        "user_data_unchanged": before == after,
        "integrity_ok": check["ok"],
        "foreign_key_violations": len(check["foreign_key_violations"]),
    }
