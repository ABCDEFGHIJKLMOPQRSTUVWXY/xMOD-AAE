# -*- coding: utf-8 -*-
"""P0-04：一致性备份、恢复、数据核对与升级中断重入。

两类反证是本文件的重点：

1. 直接复制运行中的 store.db 会丢掉仍在 -wal 里的提交 —— 所以备份必须走
   SQLite 在线备份 API。
2. 升级中途被中断后重跑 migrate() 必须补到目标版本且不动用户数据。
"""
from __future__ import annotations

import os
import shutil
import sqlite3

import pytest

from storage.backup import (
    backup_database,
    check_database,
    diff_digests,
    restore_database,
    user_data_digest,
)
from storage.migrations import CURRENT_VERSION
from tests.fixtures.migration_seed import (
    WAL_SENTINEL_KEY,
    WAL_SENTINEL_VALUE,
    build_legacy_database,
    build_seed_database,
    release,
    run_migration_drill,
)


def _sentinel_present(db_path: str) -> bool:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (WAL_SENTINEL_KEY,)
        ).fetchone()
    except sqlite3.OperationalError:
        # 连表都没建出来：整份 schema 还在 WAL 里，这正是复制法的极端后果
        return False
    finally:
        conn.close()
    return row is not None and row[0] == WAL_SENTINEL_VALUE


def _table_names(db_path: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    finally:
        conn.close()


@pytest.fixture()
def seed(tmp_path):
    db_path = str(tmp_path / "seed.db")
    ctx = build_seed_database(db_path, str(tmp_path))
    yield db_path, ctx, str(tmp_path)
    release(ctx)


def test_seed_has_active_wal(seed):
    db_path, ctx, _ = seed
    assert ctx["wal_bytes"] > 0, "种子必须留下活跃 WAL，否则本组测试失去意义"
    assert os.path.exists(db_path + "-wal")
    assert _sentinel_present(db_path), "活着打开时应该读得到哨兵行"


def test_online_backup_includes_wal_writes(seed):
    db_path, _ctx, tmp = seed
    dest = os.path.join(tmp, "backup.db")
    receipt = backup_database(db_path, dest)

    assert receipt["bytes"] > 0
    assert os.path.exists(dest) and not os.path.exists(dest + "-wal")
    assert _sentinel_present(dest), "在线备份必须包含仅存在于 WAL 中的提交"


def test_naive_file_copy_loses_wal_writes(seed):
    db_path, _ctx, tmp = seed
    naive = os.path.join(tmp, "naive-copy.db")
    shutil.copyfile(db_path, naive)

    assert not _sentinel_present(naive), (
        "只复制 store.db 就丢掉了 WAL 中的提交——这正是不能用复制做备份的原因"
    )
    assert "books" not in _table_names(naive), (
        "极端情况下连表都还在 WAL 里：复制出来的文件几乎是空库"
    )


def test_restore_roundtrip_preserves_user_digest(seed):
    db_path, _ctx, tmp = seed
    dest = os.path.join(tmp, "restore.db")
    backup = os.path.join(tmp, "backup.db")

    backup_database(db_path, backup)
    before = user_data_digest(backup)

    receipt = restore_database(backup, dest)
    assert receipt["check"]["ok"]
    after = user_data_digest(dest)
    assert diff_digests(before, after)["equal"], "恢复后的关键记录必须逐表一致"
    assert _sentinel_present(dest)


def test_restore_replaces_existing_database_and_drops_stale_wal(seed):
    db_path, _ctx, tmp = seed
    backup = os.path.join(tmp, "backup.db")
    backup_database(db_path, backup)

    target = os.path.join(tmp, "target.db")
    empty = sqlite3.connect(target)
    empty.execute("CREATE TABLE marker(x)")
    empty.commit()
    empty.close()
    with open(target + "-wal", "wb") as f:
        f.write(b"stale-wal")

    restore_database(backup, target)
    assert not os.path.exists(target + "-wal")
    assert _sentinel_present(target)


def test_digest_detects_mutation(seed):
    db_path, _ctx, tmp = seed
    copy_path = os.path.join(tmp, "mutated.db")
    backup_database(db_path, copy_path)

    before = user_data_digest(copy_path)
    conn = sqlite3.connect(copy_path)
    conn.execute("UPDATE books SET title = title || '-改'")
    conn.commit()
    conn.close()
    after = user_data_digest(copy_path)

    diff = diff_digests(before, after)
    assert not diff["equal"]
    assert diff["changed_tables"] == ["books"]


def test_check_database_reports_clean_schema(seed):
    db_path, _ctx, _tmp = seed
    check = check_database(db_path)
    assert check["ok"]
    assert check["integrity"] == ["ok"]
    assert check["foreign_key_violations"] == []
    assert check["user_version"] == CURRENT_VERSION


@pytest.mark.parametrize(
    "fault_sql",
    [
        "PRAGMA user_version = 1",
        "PRAGMA user_version = 2",
        "PRAGMA user_version = 3",
    ],
)
def test_migration_drill_reenters_after_interrupt(tmp_path, fault_sql):
    db_path = str(tmp_path / "legacy.db")
    legacy = build_legacy_database(db_path)
    assert legacy["user_version"] == 0, "旧库必须停在 version 0，否则不是升级路径"

    result = run_migration_drill(db_path, fault_sql)

    assert result["interrupted"] is True
    assert fault_sql in result["error"]
    assert result["final_version"] == CURRENT_VERSION
    assert result["user_data_unchanged"] is True
    assert result["integrity_ok"] is True
    assert result["foreign_key_violations"] == 0
