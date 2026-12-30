# -*- coding: utf-8 -*-
"""P5-04：schema 版本拒绝、快照/回退/导出回放与两类演练。"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load():
    path = REPO_ROOT / "scripts" / "p5" / "rollback.py"
    spec = importlib.util.spec_from_file_location("p5_rollback", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_schema_newer_than_program_is_refused(tmp_path):
    from character_engine.character_store import CharacterStore
    from storage.errors import SchemaVersionError
    from storage.migrations import CURRENT_VERSION

    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    conn = sqlite3.connect(db_path)
    conn.execute(f"PRAGMA user_version = {CURRENT_VERSION + 1}")
    conn.commit()
    conn.close()
    store.close()

    with pytest.raises(SchemaVersionError) as excinfo:
        CharacterStore(db_path).init_db()
    assert "拒绝" in str(excinfo.value)


def test_snapshot_excludes_secrets_and_restores(tmp_path):
    mod = _load()
    from storage.backup import user_data_digest

    data = tmp_path / "data"
    data.mkdir()
    mod._seed_db(str(data / "store.db"))
    (data / "secrets.json").write_text('{"llm_api_key": "keep"}', encoding="utf-8")

    snap = tmp_path / "snap"
    info = mod.snapshot(data, snap)
    from storage.migrations import CURRENT_VERSION

    assert info["schemaVersion"] == CURRENT_VERSION
    assert info["secretsPresent"] is True
    assert not (snap / "secrets.json").exists()
    exported = json.loads((snap / "manual-export.json").read_text(encoding="utf-8"))
    assert all(item["key"] != "llm_api_key" for item in exported["settings"])

    target = tmp_path / "restored"
    target.mkdir()
    result = mod.restore(snap, target)
    assert result["integrityOk"] is True
    assert result["equalToSnapshot"] is True
    assert result["changedTables"] == []
    assert user_data_digest(str(target / "store.db"))["overall"] == info["digest"]


def test_restore_refuses_while_instance_lock_held(tmp_path):
    mod = _load()
    from server.lifecycle import InstanceLock

    data = tmp_path / "data"
    data.mkdir()
    mod._seed_db(str(data / "store.db"))
    snap = tmp_path / "snap"
    mod.snapshot(data, snap)

    lock = InstanceLock(str(data)).acquire()
    try:
        with pytest.raises(SystemExit) as excinfo:
            mod.restore(snap, data)
        assert "正在使用" in str(excinfo.value)
    finally:
        lock.release()

    assert mod.restore(snap, data)["integrityOk"] is True


def test_replay_restores_new_manual_edits_after_rollback(tmp_path):
    mod = _load()
    data = tmp_path / "data"
    data.mkdir()
    mod._seed_db(str(data / "store.db"))
    snap = tmp_path / "snap"
    mod.snapshot(data, snap)

    new_db = str(data / "store.db")
    conn = sqlite3.connect(new_db)
    conn.execute("UPDATE voice_map SET voice_id = 'v-new' WHERE speaker_name = '甲'")
    conn.execute("UPDATE books SET position = '9,9' WHERE id = 'b1'")
    conn.execute(
        "INSERT INTO manual_overrides(book_id, target_kind, target_id, value_json,"
        " revision, source) VALUES ('b1', 'segment_speaker', 'ch0:p1:s0', ?, 2, 'ui')",
        (json.dumps({"character_id": 2}),),
    )
    conn.commit()
    conn.close()
    exported = mod.export_manual(new_db)

    assert mod.restore(snap, data)["equalToSnapshot"] is True
    stats = mod.replay_manual(new_db, exported)
    assert stats["voiceMap"] >= 2
    conn = sqlite3.connect(new_db)
    assert conn.execute(
        "SELECT voice_id FROM voice_map WHERE speaker_name = '甲'"
    ).fetchone()[0] == "v-new"
    assert conn.execute("SELECT position FROM books WHERE id = 'b1'").fetchone()[0] == "9,9"
    assert conn.execute(
        "SELECT COUNT(*) FROM manual_overrides WHERE book_id = 'b1'"
    ).fetchone()[0] == 2
    conn.close()


def test_two_case_drill(tmp_path):
    mod = _load()
    result = mod.drill(tmp_path / "drill.json")
    assert result["ok"] is True
    assert result["cases"]["A_no_new_writes"]["digestEqual"] is True
    assert result["cases"]["B_new_writes"]["naiveRollbackEqualsSnapshot"] is True
    assert result["cases"]["B_new_writes"]["voiceAfterReplay"] == "v-new"
    assert result["cases"]["B_new_writes"]["manualOverridesAfterReplay"] == 2
