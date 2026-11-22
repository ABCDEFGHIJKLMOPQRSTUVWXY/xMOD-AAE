# -*- coding: utf-8 -*-
"""P0-04 备份/恢复/核对命令行。

用法（仓库根）：

    .venv\\Scripts\\python.exe scripts\\p0\\backup_db.py backup --src store.db --dest backup.db
    .venv\\Scripts\\python.exe scripts\\p0\\backup_db.py verify --db backup.db
    .venv\\Scripts\\python.exe scripts\\p0\\backup_db.py digest --db store.db --json out.json
    .venv\\Scripts\\python.exe scripts\\p0\\backup_db.py restore --src backup.db --dest restore.db

安全默认：源/目标落在真实数据目录（%APPDATA%/xMOD-AAE，或 XMOD_AAE_DATA_DIR 指向
的位置）时拒绝执行，除非显式给出 --allow-real-data。报告里只有行数与摘要，没有
任何列值。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from config import get_app_data_dir  # noqa: E402
from storage.backup import (  # noqa: E402
    backup_database,
    check_database,
    restore_database,
    user_data_digest,
)


def _assert_safe(path: str, allow_real: bool) -> None:
    if allow_real:
        return
    real = os.path.abspath(get_app_data_dir())
    target = os.path.abspath(path)
    if target == real or target.startswith(real + os.sep):
        raise SystemExit(
            f"拒绝操作真实数据目录内的文件：{target}\n"
            f"确需操作请加 --allow-real-data（会改动你的真实库）"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="p0-backup")
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="在线备份")
    p_backup.add_argument("--src", required=True)
    p_backup.add_argument("--dest", required=True)

    p_restore = sub.add_parser("restore", help="用备份覆盖目标库")
    p_restore.add_argument("--src", required=True)
    p_restore.add_argument("--dest", required=True)

    p_verify = sub.add_parser("verify", help="完整性 + 外键检查")
    p_verify.add_argument("--db", required=True)

    p_digest = sub.add_parser("digest", help="用户数据摘要")
    p_digest.add_argument("--db", required=True)

    for p in (p_backup, p_restore, p_verify, p_digest):
        p.add_argument("--json", default="", help="把结果写到该路径")
        p.add_argument("--allow-real-data", action="store_true")

    args = parser.parse_args(argv)
    payload: dict

    if args.command == "backup":
        _assert_safe(args.src, args.allow_real_data)
        _assert_safe(args.dest, args.allow_real_data)
        payload = backup_database(args.src, args.dest)
    elif args.command == "restore":
        _assert_safe(args.dest, args.allow_real_data)
        payload = restore_database(args.src, args.dest)
    elif args.command == "verify":
        _assert_safe(args.db, args.allow_real_data)
        payload = check_database(args.db)
    else:
        _assert_safe(args.db, args.allow_real_data)
        payload = user_data_digest(args.db)

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if payload.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
