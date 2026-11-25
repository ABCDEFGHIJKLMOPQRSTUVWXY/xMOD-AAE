# -*- coding: utf-8 -*-
"""P5-04：切换后的回退与保留（快照 / 导出 / 回放 / 演练）。

三条边界写死在实现里：

- 回退包**不包含** secrets.json：凭据不随备份回滚、不被覆盖、不导出；
- 恢复前必须能拿到数据目录锁：有实例在跑就拒绝（--force 只给确认过的人用）；
- 恢复旧快照**不是时间机器**：新库里的新人工修改要先 export 再 replay，
  因此 restore 会报告与快照的差异表，而不是宣称「无损」。

子命令：

    snapshot --data-dir D --out SNAP
    restore  --snapshot SNAP --data-dir D [--force]
    export   --db PATH --out FILE
    replay   --db PATH --export FILE
    drill    [--json PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

SECRET_KEYS = {"llm_api_key", "mimo_api_key"}
DB_NAME = "store.db"


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _user_version(path: str) -> int:
    conn = _connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def export_manual(db_path: str) -> dict[str, Any]:
    """导出人工修改（不含凭据）：进度、角色音色、音色映射、人工覆盖、设置。"""
    conn = _connect(db_path)
    try:
        payload: dict[str, Any] = {
            "format": 1,
            "schemaVersion": int(conn.execute("PRAGMA user_version").fetchone()[0]),
            "exportedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "books": [
                dict(row)
                for row in conn.execute("SELECT id, title, position FROM books")
            ],
            "characters": [
                dict(row)
                for row in conn.execute(
                    "SELECT id, book_id, name, voice_id FROM characters"
                )
            ],
            "voiceMap": [
                dict(row)
                for row in conn.execute(
                    "SELECT book_id, speaker_name, voice_id FROM voice_map"
                )
            ],
            "settings": [
                dict(row)
                for row in conn.execute("SELECT key, value FROM settings")
                if str(row["key"]) not in SECRET_KEYS
            ],
            "manualOverrides": [],
        }
        if _table_exists(conn, "manual_overrides"):
            payload["manualOverrides"] = [
                dict(row)
                for row in conn.execute(
                    "SELECT book_id, target_kind, target_id, value_json,"
                    " previous_json, revision, source FROM manual_overrides"
                )
            ]
        return payload
    finally:
        conn.close()


def replay_manual(db_path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """把导出的人工修改应用到目标库；幂等，缺表/缺行只跳过不报错。"""
    stats: dict[str, Any] = {
        "booksPosition": 0,
        "characters": 0,
        "voiceMap": 0,
        "manualOverrides": 0,
        "settings": 0,
        "skipped": [],
    }
    conn = _connect(db_path)
    try:
        for book in payload.get("books", []):
            cursor = conn.execute(
                "UPDATE books SET position = ? WHERE id = ?",
                (book.get("position", "0,0"), book.get("id")),
            )
            stats["booksPosition"] += cursor.rowcount
        for char in payload.get("characters", []):
            cursor = conn.execute(
                "UPDATE characters SET name = ?, voice_id = ?"
                " WHERE id = ? AND book_id = ?",
                (char.get("name", ""), char.get("voice_id", ""), char.get("id"), char.get("book_id")),
            )
            stats["characters"] += cursor.rowcount
        for item in payload.get("voiceMap", []):
            conn.execute(
                "INSERT INTO voice_map(book_id, speaker_name, voice_id)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(book_id, speaker_name) DO UPDATE SET voice_id = excluded.voice_id",
                (item["book_id"], item["speaker_name"], item["voice_id"]),
            )
            stats["voiceMap"] += 1
        if _table_exists(conn, "manual_overrides"):
            for item in payload.get("manualOverrides", []):
                conn.execute(
                    "INSERT OR REPLACE INTO manual_overrides(book_id, target_kind,"
                    " target_id, value_json, previous_json, revision, source)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["book_id"],
                        item["target_kind"],
                        item["target_id"],
                        item.get("value_json", "{}"),
                        item.get("previous_json"),
                        int(item.get("revision", 1)),
                        item.get("source", "rollback-export"),
                    ),
                )
                stats["manualOverrides"] += 1
        else:
            stats["skipped"].append("manual_overrides: 目标库没有该表（旧 schema）")
        for item in payload.get("settings", []):
            if str(item.get("key")) in SECRET_KEYS:
                stats["skipped"].append(f"settings[{item.get('key')}]: 凭据不导出")
                continue
            conn.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (item.get("key"), item.get("value", "")),
            )
            stats["settings"] += 1
        conn.commit()
    finally:
        conn.close()
    return stats


def _lock_available(data_dir: Path) -> tuple[bool, str]:
    from server.lifecycle import InstanceLock, InstanceLockError

    lock = InstanceLock(str(data_dir))
    try:
        lock.acquire()
        lock.release()
        return True, ""
    except InstanceLockError as exc:
        return False, str(exc)
    except OSError as exc:
        return False, f"无法获取目录锁：{exc}"


def snapshot(data_dir: Path, out: Path) -> dict[str, Any]:
    """一致性备份 + 人工修改导出 + 清单；不复制 secrets.json。"""
    from storage.backup import backup_database, check_database, user_data_digest

    data_dir = Path(data_dir).expanduser().resolve()
    out = Path(out).expanduser().resolve()
    db_path = data_dir / DB_NAME
    if not db_path.is_file():
        raise SystemExit(f"数据目录里没有 {DB_NAME}：{data_dir}")
    out.mkdir(parents=True, exist_ok=True)
    backup = out / DB_NAME
    backup_database(str(db_path), str(backup))
    payload = export_manual(str(db_path))
    (out / "manual-export.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "format": 1,
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sourceDataDir": str(data_dir),
        "schemaVersion": check_database(str(backup))["user_version"],
        "digest": user_data_digest(str(backup)),
        "secretsPresent": (data_dir / "secrets.json").is_file(),
        "secretsIncluded": False,
        "files": [DB_NAME, "manual-export.json"],
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "snapshot": str(out),
        "schemaVersion": manifest["schemaVersion"],
        "digest": manifest["digest"]["overall"],
        "secretsPresent": manifest["secretsPresent"],
        "books": len(payload["books"]),
    }


def restore(snap: Path, data_dir: Path, *, force: bool = False) -> dict[str, Any]:
    """恢复快照到数据目录；报告与快照的差异，不宣称无损。"""
    from storage.backup import check_database, diff_digests, restore_database, user_data_digest

    snap = Path(snap).expanduser().resolve()
    data_dir = Path(data_dir).expanduser().resolve()
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    backup = snap / DB_NAME
    if not backup.is_file():
        raise SystemExit(f"快照缺少 {DB_NAME}：{snap}")

    ok, reason = _lock_available(data_dir)
    if not ok and not force:
        raise SystemExit(f"数据目录正在使用，拒绝恢复：{reason}")

    current_version = None
    target = data_dir / DB_NAME
    if target.is_file():
        current_version = _user_version(str(target))
    if current_version is not None and int(manifest["schemaVersion"]) > current_version:
        raise SystemExit(
            f"快照 schema {manifest['schemaVersion']} 高于目标库 {current_version}："
            "回退到更旧程序前先确认程序版本"
        )

    # 停服后的目标目录里如果还留着 WAL，先清掉，避免旧页混进新文件。
    for suffix in ("-wal", "-shm"):
        stale = Path(str(target) + suffix)
        if stale.exists():
            stale.unlink()
    data_dir.mkdir(parents=True, exist_ok=True)
    restore_database(str(backup), str(target))
    check = check_database(str(target))
    after = user_data_digest(str(target))
    diff = diff_digests(manifest["digest"], after)
    return {
        "restored": str(target),
        "schemaVersion": check["user_version"],
        "integrityOk": check["ok"],
        "foreignKeyViolations": len(check["foreign_key_violations"]),
        "equalToSnapshot": diff["equal"],
        "changedTables": diff["changed_tables"],
        "consistentBackup": True,
        "note": "恢复只回到快照时刻；快照之后的新人工修改必须 export/replay 补回。",
    }


def _seed_db(db_path: str) -> None:
    from character_engine.character_store import CharacterStore

    store = CharacterStore(db_path)
    store.init_db()
    conn = store._connect()
    conn.executescript(
        """
        INSERT INTO books(id, title, filepath, position) VALUES
            ('b1', '书一', 'b1.txt', '3,1'), ('b2', '书二', 'b2.txt', '0,0');
        INSERT INTO characters(book_id, name, voice_id) VALUES
            ('b1', '甲', 'v-a'), ('b1', '乙', 'v-b');
        INSERT INTO voice_map(book_id, speaker_name, voice_id) VALUES
            ('b1', '甲', 'v-a'), ('b1', '_narrator_', 'v-n');
        INSERT INTO settings(key, value) VALUES
            ('llm_model', 'm1'), ('llm_api_key', 'secret-should-not-export');
        """
    )
    conn.execute(
        "INSERT INTO manual_overrides(book_id, target_kind, target_id, value_json,"
        " revision, source) VALUES ('b1', 'segment_speaker', 'ch0:p0:s0', ?, 1, 'ui')",
        (json.dumps({"character_id": 1}),),
    )
    conn.commit()
    store.close()


def drill(out_json: Path) -> dict[str, Any]:
    from storage.backup import diff_digests, user_data_digest

    started = time.perf_counter()
    result: dict[str, Any] = {"cases": {}, "ok": False}
    with tempfile.TemporaryDirectory(prefix="xmod-p5-rollback-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        original = root / "original"
        original.mkdir()
        _seed_db(str(original / DB_NAME))
        (original / "secrets.json").write_text('{"llm_api_key": "keep-me"}', encoding="utf-8")
        snap = root / "snap"
        result["snapshot"] = snapshot(original, snap)
        seeded_digest = user_data_digest(str(original / DB_NAME))

        # A：切换后新库没有新写入 —— 回退到快照应当与快照一致。
        case_a = root / "case-a"
        shutil.copytree(original, case_a)
        before_a = user_data_digest(str(case_a / DB_NAME))
        restore_a = restore(snap, case_a)
        after_a = user_data_digest(str(case_a / DB_NAME))
        result["cases"]["A_no_new_writes"] = {
            "restore": restore_a,
            "digestEqual": diff_digests(before_a, after_a)["equal"],
            "secretsUntouched": (case_a / "secrets.json").read_text(encoding="utf-8")
            == '{"llm_api_key": "keep-me"}',
            "ok": restore_a["integrityOk"]
            and diff_digests(before_a, after_a)["equal"]
            and restore_a["equalToSnapshot"]
            and not restore_a["changedTables"],
        }

        # B：新库已有新人工修改 —— 先导出再回退再回放，回退本身不是无损。
        case_b = root / "case-b"
        shutil.copytree(original, case_b)
        conn = _connect(str(case_b / DB_NAME))
        conn.execute("UPDATE voice_map SET voice_id = 'v-new' WHERE speaker_name = '甲'")
        conn.execute("UPDATE characters SET voice_id = 'v-new' WHERE name = '甲'")
        conn.execute("UPDATE books SET position = '9,9' WHERE id = 'b1'")
        conn.execute(
            "INSERT INTO manual_overrides(book_id, target_kind, target_id, value_json,"
            " revision, source) VALUES ('b1', 'segment_speaker', 'ch0:p1:s0', ?, 2, 'ui')",
            (json.dumps({"character_id": 2}),),
        )
        conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('narrator_voice', 'v-new-n')")
        conn.commit()
        conn.close()
        exported = export_manual(str(case_b / DB_NAME))
        exported_path = root / "case-b-export.json"
        exported_path.write_text(json.dumps(exported, ensure_ascii=False, indent=2), encoding="utf-8")
        result["cases"]["B_export_preview"] = {
            "hasNewVoice": any(
                item["speaker_name"] == "甲" and item["voice_id"] == "v-new"
                for item in exported["voiceMap"]
            ),
            "secretExcluded": all(item["key"] != "llm_api_key" for item in exported["settings"]),
        }

        restore_b = restore(snap, case_b)
        naive = user_data_digest(str(case_b / DB_NAME))
        naive_diff = diff_digests(seeded_digest, naive)
        replay = replay_manual(str(case_b / DB_NAME), exported)
        final = _connect(str(case_b / DB_NAME))
        voice = final.execute(
            "SELECT voice_id FROM voice_map WHERE book_id = 'b1' AND speaker_name = '甲'"
        ).fetchone()[0]
        position = final.execute("SELECT position FROM books WHERE id = 'b1'").fetchone()[0]
        overrides = final.execute(
            "SELECT COUNT(*) FROM manual_overrides WHERE book_id = 'b1'"
        ).fetchone()[0]
        settings_value = final.execute(
            "SELECT value FROM settings WHERE key = 'narrator_voice'"
        ).fetchone()
        final.close()
        result["cases"]["B_new_writes"] = {
            "restore": restore_b,
            "naiveRollbackEqualsSnapshot": naive_diff["equal"],
            "replay": replay,
            "voiceAfterReplay": voice,
            "positionAfterReplay": position,
            "manualOverridesAfterReplay": overrides,
            "narratorVoiceAfterReplay": None if settings_value is None else settings_value[0],
            "secretsUntouched": (case_b / "secrets.json").read_text(encoding="utf-8")
            == '{"llm_api_key": "keep-me"}',
            "ok": restore_b["integrityOk"]
            and naive_diff["equal"]
            and voice == "v-new"
            and position == "9,9"
            and overrides == 2
            and settings_value is not None
            and settings_value[0] == "v-new-n",
        }

    result["ok"] = result["cases"]["A_no_new_writes"]["ok"] and result["cases"]["B_new_writes"]["ok"]
    result["elapsedSeconds"] = round(time.perf_counter() - started, 2)
    result["generatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-04 回退与保留工具")
    sub = parser.add_subparsers(dest="action", required=True)

    p = sub.add_parser("snapshot")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("restore")
    p.add_argument("--snapshot", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("export")
    p.add_argument("--db", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("replay")
    p.add_argument("--db", required=True)
    p.add_argument("--export", required=True)

    p = sub.add_parser("drill")
    p.add_argument("--json", default=str(REPO_ROOT / "dist" / "rollback" / "rollback-drill.json"))

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.action == "snapshot":
        print(json.dumps(snapshot(Path(args.data_dir), Path(args.out)), ensure_ascii=False, indent=2))
        return 0
    if args.action == "restore":
        print(json.dumps(restore(Path(args.snapshot), Path(args.data_dir), force=args.force), ensure_ascii=False, indent=2))
        return 0
    if args.action == "export":
        payload = export_manual(args.db)
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"export": args.out, "books": len(payload["books"])}, ensure_ascii=False))
        return 0
    if args.action == "replay":
        payload = json.loads(Path(args.export).read_text(encoding="utf-8"))
        print(json.dumps(replay_manual(args.db, payload), ensure_ascii=False, indent=2))
        return 0
    result = drill(Path(args.json))
    print(json.dumps({"ok": result["ok"], "report": str(Path(args.json).resolve())}, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
