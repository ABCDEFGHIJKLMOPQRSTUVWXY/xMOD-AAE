# -*- coding: utf-8 -*-
"""P5-08 正式库切换工具：备份 → 副本演练 → 就地迁移 → 核对。

安全边界：

- 备份不复制 `secrets.json`（凭据不动），只复制 `store.db`、`books/`、`cache/`；
- 就地迁移前必须存在带 manifest 的备份，且数据目录锁空闲；
- 副本演练把真实库复制到临时目录再迁移，先验证差异再决定是否切换。

用法::

    python scripts/p5/switch_library.py backup  --out dist/user-switch/backup-1
    python scripts/p5/switch_library.py rehearse --out dist/user-switch/rehearsal.json
    python scripts/p5/switch_library.py switch  --backup dist/user-switch/backup-1
    python scripts/p5/switch_library.py verify
"""
from __future__ import annotations

import argparse
import hashlib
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
sys.path.insert(0, str(REPO_ROOT / "src"))

TABLES = ("books", "chapters", "segments", "characters", "analysis_versions")


def app_data_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "xMOD-AAE"


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _copy_db(source: Path, target: Path) -> None:
    """用 SQLite 在线备份 API 复制：WAL 下也能得到一致副本。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def counts(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {"userVersion": conn.execute("PRAGMA user_version").fetchone()[0]}
    for table in TABLES:
        try:
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            out[table] = None
    try:
        out["positions"] = conn.execute(
            "SELECT COUNT(*) FROM books WHERE chapter_index IS NOT NULL OR chunk_index IS NOT NULL"
        ).fetchone()[0]
    except sqlite3.Error:
        out["positions"] = None
    out["integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
    out["foreignKeyViolations"] = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    return out


def _lock_free(data_dir: Path) -> tuple[bool, str]:
    from server.lifecycle import InstanceLock, InstanceLockError

    lock = InstanceLock(str(data_dir))
    try:
        lock.acquire()
        lock.release()
        return True, ""
    except InstanceLockError as exc:  # noqa: BLE001
        return False, str(exc)


def backup(data_dir: Path, out: Path) -> dict[str, Any]:
    ok, reason = _lock_free(data_dir)
    if not ok:
        raise SystemExit(f"数据目录被占用，先停止应用：{reason}")
    db = data_dir / "store.db"
    if not db.is_file():
        raise SystemExit(f"找不到 {db}")
    out.mkdir(parents=True, exist_ok=True)
    _copy_db(db, out / "store.db")
    for name in ("books", "cache"):
        source = data_dir / name
        target = out / name
        if not source.is_dir():
            continue
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
    conn = _connect(out / "store.db")
    try:
        info = counts(conn)
    finally:
        conn.close()
    manifest = {
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(data_dir),
        "counts": info,
        "secretsIncluded": False,
        "files": sorted(p.name for p in out.iterdir()),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def rehearse(data_dir: Path, out: Path) -> dict[str, Any]:
    from storage.migrations import migrate

    db = data_dir / "store.db"
    workdir = Path(tempfile.mkdtemp(prefix="xmod-switch-rehearse-"))
    target = workdir / "store.db"
    _copy_db(db, target)
    before_conn = _connect(target)
    try:
        before = counts(before_conn)
    finally:
        before_conn.close()
    conn = _connect(target)
    try:
        version = migrate(conn)
        conn.commit()
    finally:
        conn.close()
    conn = _connect(target)
    try:
        after = counts(conn)
    finally:
        conn.close()
    preserved = {
        key: before.get(key) == after.get(key)
        for key in ("books", "chapters", "segments", "characters", "positions")
    }
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(db),
        "copy": str(target),
        "before": before,
        "after": after,
        "targetVersion": version,
        "preserved": preserved,
        "ok": all(preserved.values()) and after.get("integrity") == "ok"
        and after.get("foreignKeyViolations") == 0,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(workdir, ignore_errors=True)
    return payload


def switch(data_dir: Path, backup_dir: Path) -> dict[str, Any]:
    from storage.migrations import migrate

    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"备份缺少 manifest：{manifest_path}（拒绝就地迁移）")
    ok, reason = _lock_free(data_dir)
    if not ok:
        raise SystemExit(f"数据目录被占用，先停止应用：{reason}")
    db = data_dir / "store.db"
    conn = _connect(db)
    try:
        before = counts(conn)
        version = migrate(conn)
        conn.commit()
    finally:
        conn.close()
    conn = _connect(db)
    try:
        after = counts(conn)
    finally:
        conn.close()
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataDir": str(data_dir),
        "backup": str(backup_dir),
        "before": before,
        "after": after,
        "finalVersion": version,
        "ok": after.get("integrity") == "ok" and after.get("foreignKeyViolations") == 0,
    }
    (backup_dir / "switch-report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload


def verify(data_dir: Path) -> dict[str, Any]:
    conn = _connect(data_dir / "store.db")
    try:
        return counts(conn)
    finally:
        conn.close()


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-08 正式库切换")
    parser.add_argument("action", choices=("backup", "rehearse", "switch", "verify"))
    parser.add_argument("--data-dir", default=str(app_data_dir()))
    parser.add_argument("--out", default="")
    parser.add_argument("--backup", default="")
    args = parser.parse_args(list(argv) if argv is not None else None)
    data_dir = Path(args.data_dir)
    if args.action == "backup":
        out = Path(args.out or REPO_ROOT / "dist" / "user-switch" / time.strftime("backup-%Y%m%d-%H%M%S"))
        print(json.dumps(backup(data_dir, out), ensure_ascii=False, indent=2))
        return 0
    if args.action == "rehearse":
        out = Path(args.out or REPO_ROOT / "dist" / "user-switch" / "rehearsal.json")
        payload = rehearse(data_dir, out)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 1
    if args.action == "switch":
        if not args.backup:
            raise SystemExit("switch 必须给 --backup（带 manifest 的备份目录）")
        payload = switch(data_dir, Path(args.backup))
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 1
    print(json.dumps(verify(data_dir), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
