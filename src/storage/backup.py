# -*- coding: utf-8 -*-
"""SQLite 一致性备份、恢复与数据核对（P0-04）。

为什么不能直接复制 `store.db`：库跑在 WAL 模式，最后若干次提交可能仍在
`store.db-wal` 里，主库文件不是完整快照；复制主库会得到更旧的快照，甚至把
正在写的页复制成半写状态。这里统一走 SQLite 在线备份 API
（`sqlite3.Connection.backup`）：它在读锁下按页复制已提交内容，包含 WAL 中
尚未 checkpoint 的数据，源库可以同时继续读写。

核对报告只输出行数与内容摘要（md5），不输出任何列值，因此不会把凭据类内容
写进报告文件。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from typing import Any

# 参与内容摘要的「用户数据 + 派生知识」表。settings 单列在 COUNT_ONLY_TABLES，
# 因为它可能留有历史密钥，只核对行数，不参与内容摘要。
DIGEST_TABLES: tuple[str, ...] = (
    "books",
    "characters",
    "voice_map",
    "chapters",
    "scenes",
    "segments",
    "scene_characters",
    "character_aliases",
    "character_states",
    "relationships",
    "narrative_states",
    "analysis_results",
    "analysis_versions",
    "processing_history",
    "memory_items",
)
COUNT_ONLY_TABLES: tuple[str, ...] = ("settings",)


def _connect(path: str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return row is not None


def backup_database(src_path: str, dest_path: str, pages: int = 256) -> dict:
    """把 `src_path` 在线备份到 `dest_path`（已存在则覆盖）。

    备份期间源库保持可读写；返回回执，不含任何业务数据内容。
    """
    dest_dir = os.path.dirname(os.path.abspath(dest_path))
    os.makedirs(dest_dir, exist_ok=True)
    started = time.perf_counter()
    src = _connect(src_path)
    try:
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst, pages=pages)
        finally:
            dst.close()
    finally:
        src.close()
    return {
        "src": os.path.abspath(src_path),
        "dest": os.path.abspath(dest_path),
        "bytes": os.path.getsize(dest_path),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def restore_database(backup_path: str, dest_path: str) -> dict:
    """用备份文件覆盖 `dest_path`，先写临时文件、校验通过后才原子替换。

    调用方必须保证没有任何连接打开 `dest_path`。替换成功后清掉旧的
    `-wal`/`-shm`：它们属于被替换掉的那份库，留着会污染新库。
    """
    dest_path = os.path.abspath(dest_path)
    dest_dir = os.path.dirname(dest_path)
    os.makedirs(dest_dir, exist_ok=True)
    tmp_path = dest_path + ".restore-tmp"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    backup_database(backup_path, tmp_path)
    check = check_database(tmp_path)
    if not check["ok"]:
        os.remove(tmp_path)
        raise RuntimeError(f"备份文件校验失败，未恢复：{check}")

    for suffix in ("-wal", "-shm"):
        stale = dest_path + suffix
        if os.path.exists(stale):
            os.remove(stale)
    os.replace(tmp_path, dest_path)
    return {
        "backup": os.path.abspath(backup_path),
        "dest": dest_path,
        "bytes": os.path.getsize(dest_path),
        "check": check,
    }


def check_database(path: str) -> dict:
    """完整性检查 + 外键检查；`ok` 为真表示两项都干净。"""
    if not os.path.exists(path):
        raise FileNotFoundError(f"数据库不存在：{path}")
    conn = _connect(path, readonly=False)
    try:
        integrity = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        fk_bad = [dict(r) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    return {
        "path": os.path.abspath(path),
        "integrity": integrity,
        "foreign_key_violations": fk_bad,
        "user_version": version,
        "journal_mode": journal,
        "ok": integrity == ["ok"] and not fk_bad,
    }


def _rows_digest(conn: sqlite3.Connection, table: str) -> dict:
    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    payload = sorted(
        json.dumps(list(r), ensure_ascii=False, default=str) for r in rows
    )
    digest = hashlib.md5("\n".join(payload).encode("utf-8")).hexdigest()
    return {"rows": len(rows), "md5": digest}


def user_data_digest(path: str) -> dict:
    """用户数据与派生知识摘要：逐表行数 + 内容 md5，以及整体 md5。

    只读打开，不修改库；缺表记为 `missing`（旧库尚未跑 V2 迁移时正常）。
    """
    conn = _connect(path, readonly=True)
    try:
        tables: dict[str, Any] = {}
        fingerprint_parts: list[str] = []
        for table in DIGEST_TABLES + COUNT_ONLY_TABLES:
            if not _table_exists(conn, table):
                tables[table] = {"missing": True}
                continue
            if table in COUNT_ONLY_TABLES:
                rows = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                tables[table] = {"rows": rows, "digest": "count-only"}
                fingerprint_parts.append(f"{table}:{rows}")
                continue
            entry = _rows_digest(conn, table)
            tables[table] = entry
            fingerprint_parts.append(f"{table}:{entry['rows']}:{entry['md5']}")
        overall = hashlib.md5("|".join(fingerprint_parts).encode("utf-8")).hexdigest()
        return {"path": os.path.abspath(path), "tables": tables, "overall": overall}
    finally:
        conn.close()


def diff_digests(before: dict, after: dict) -> dict:
    """比较两份 `user_data_digest` 结果，返回变化的表。"""
    changed = {}
    for table, entry in before["tables"].items():
        other = after["tables"].get(table, {})
        if entry != other:
            changed[table] = {"before": entry, "after": other}
    for table in after["tables"]:
        if table not in before["tables"]:
            changed[table] = {"before": None, "after": after["tables"][table]}
    return {
        "equal": before["overall"] == after["overall"],
        "changed_tables": sorted(changed.keys()),
        "detail": changed,
    }
