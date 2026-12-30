# -*- coding: utf-8 -*-
"""Studio 存储层（S-01/M2）：schema 13 迁移、五表 CRUD、级联与幂等。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from character_engine.character_store import CharacterStore
from storage.connection import connect
from storage.migrations import CURRENT_VERSION, migrate
from studio.store import StudioStore


def _make_store(tmp_path) -> tuple[StudioStore, CharacterStore]:
    db_path = str(tmp_path / "store.db")
    character_store = CharacterStore(db_path)
    character_store.init_db()
    return StudioStore(db_path), character_store


def test_schema_13_tables_and_user_version(tmp_path):
    db_path = str(tmp_path / "store.db")
    character_store = CharacterStore(db_path)
    character_store.init_db()
    conn = character_store._conn
    assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION == 13
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'studio_%'"
        ).fetchall()
    }
    assert tables == {
        "studio_projects",
        "studio_roles",
        "studio_lines",
        "studio_takes",
        "studio_exports",
    }
    assert "source" in {
        row["name"] for row in conn.execute("PRAGMA table_info(studio_roles)")
    }
    assert "role_source" in {
        row["name"] for row in conn.execute("PRAGMA table_info(studio_lines)")
    }
    assert migrate(conn) == 13  # 幂等
    character_store.close()


def test_v11_database_upgrades_to_v13(tmp_path):
    db_path = str(tmp_path / "legacy.db")
    character_store = CharacterStore(db_path)
    character_store.init_db()
    conn = character_store._conn
    # 模拟 v11 旧库：拆掉 v12 的表并把版本退回去
    for table in (
        "studio_exports",
        "studio_takes",
        "studio_lines",
        "studio_roles",
        "studio_projects",
    ):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute("PRAGMA user_version = 11")
    conn.commit()
    assert migrate(conn) == 13
    names = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'studio_%'"
        ).fetchall()
    }
    assert len(names) == 5
    assert "source" in {
        row["name"] for row in conn.execute("PRAGMA table_info(studio_roles)")
    }
    assert "role_source" in {
        row["name"] for row in conn.execute("PRAGMA table_info(studio_lines)")
    }
    character_store.close()


def test_v12_database_upgrades_to_v13_with_backfill(tmp_path):
    db_path = str(tmp_path / "v12.db")
    character_store = CharacterStore(db_path)
    character_store.init_db()
    conn = character_store._conn
    # 模拟 M1 的 v12 结构：去掉 v13 新增列
    conn.execute("ALTER TABLE studio_roles DROP COLUMN source")
    conn.execute("ALTER TABLE studio_lines DROP COLUMN role_source")
    conn.execute("PRAGMA user_version = 12")
    conn.execute(
        "INSERT INTO studio_projects (id, title) VALUES ('p1', '旧项目')"
    )
    conn.execute(
        "INSERT INTO studio_roles (id, project_id, name, voice_mode, voice_id) "
        "VALUES ('r1', 'p1', '旁白', 'preset', '冰糖')"
    )
    conn.execute(
        "INSERT INTO studio_lines (id, project_id, idx, text, role_id) "
        "VALUES ('l1', 'p1', 0, '旧行。', 'r1')"
    )
    conn.execute(
        "INSERT INTO studio_lines (id, project_id, idx, text, role_id) "
        "VALUES ('l2', 'p1', 1, '未分配。', NULL)"
    )
    conn.commit()
    assert migrate(conn) == 13
    assert conn.execute(
        "SELECT source FROM studio_roles WHERE id = 'r1'"
    ).fetchone()[0] == "user"
    assert conn.execute(
        "SELECT role_source FROM studio_lines WHERE id = 'l1'"
    ).fetchone()[0] == "rule"
    assert conn.execute(
        "SELECT role_source FROM studio_lines WHERE id = 'l2'"
    ).fetchone()[0] == ""
    character_store.close()


def test_project_role_line_take_export_crud_and_cascade(tmp_path):
    store, character_store = _make_store(tmp_path)
    try:
        project = store.create_project("p1", "我的项目", {"narratorRoleId": "r-n"})
        assert project["title"] == "我的项目" and project["source_type"] == "script"
        assert store.get_project("p1")["settings_json"] == '{"narratorRoleId": "r-n"}'

        store.create_role(
            {
                "id": "r-n",
                "project_id": "p1",
                "name": "旁白",
                "voice_mode": "preset",
                "voice_id": "冰糖",
            }
        )
        store.create_role(
            {
                "id": "r-a",
                "project_id": "p1",
                "name": "李明",
                "alias": "明哥",
                "voice_mode": "voicedesign",
                "voice_description": "低沉男声",
            }
        )
        roles = store.list_roles("p1")
        assert [role["id"] for role in roles] == ["r-n", "r-a"]
        updated = store.update_role("r-a", {"name": "李小明", "voice_id": "x", "bogus": 1})
        assert updated is not None and updated["name"] == "李小明" and updated["voice_id"] == "x"

        store.create_lines(
            [
                {"id": "l1", "project_id": "p1", "idx": 0, "text": "第一句。", "role_id": "r-n"},
                {"id": "l2", "project_id": "p1", "idx": 1, "text": "第二句。", "role_id": "r-a"},
            ]
        )
        assert [line["id"] for line in store.list_lines("p1")] == ["l1", "l2"]
        store.update_line("l1", {"status": "ok", "audio_key": "a" * 32, "duration_ms": 100})
        assert store.get_line("l1")["status"] == "ok"

        store.insert_take(
            {
                "id": "t1",
                "line_id": "l1",
                "cache_key": "a" * 32,
                "audio_path": f"{'a' * 32}.wav",
                "params_json": "{}",
                "selected": True,
            }
        )
        assert store.get_take("t1")["selected"] == 1
        store.clear_take_selection("l1")
        store.mark_take_selected("l1", "t1")
        assert [take["selected"] for take in store.list_takes("l1")] == [1]

        store.insert_export(
            {"id": "e1", "project_id": "p1", "format": "wav", "path": "exports/p1/e1.wav", "timeline_json": "{}"}
        )
        assert store.get_export("e1")["format"] == "wav"
        assert [row["id"] for row in store.list_exports("p1")] == ["e1"]

        store.reorder_lines("p1", ["l2", "l1"])
        assert [line["id"] for line in store.list_lines("p1")] == ["l2", "l1"]

        assert store.list_projects()[0]["line_count"] == 2
        store.update_project("p1", {"title": "新标题", "source_type": "ignored"})
        assert store.get_project("p1")["title"] == "新标题"
        assert store.get_project("p1")["source_type"] == "script"

        # 删角色：行 role_id 置 NULL（ON DELETE SET NULL）
        store.delete_role("r-a")
        assert store.get_line("l2")["role_id"] is None

        # 删项目：级联清空
        store.delete_project("p1")
        assert store.get_project("p1") is None
        assert store.list_roles("p1") == []
        assert store.list_lines("p1") == []
        assert store.list_takes("l1") == []
        assert store.list_exports("p1") == []
    finally:
        store.close()
        character_store.close()


def test_unknown_rows_return_none(tmp_path):
    store, character_store = _make_store(tmp_path)
    try:
        assert store.get_project("missing") is None
        assert store.get_role("missing") is None
        assert store.get_line("missing") is None
        assert store.get_take("missing") is None
        assert store.get_export("missing") is None
        assert store.update_role("missing", {"name": "x"}) is None
        assert store.delete_project("missing") is False
    finally:
        store.close()
        character_store.close()
