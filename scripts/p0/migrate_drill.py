# -*- coding: utf-8 -*-
"""P0-04 升级中断演练命令行。

默认在临时目录构造旧库（V1 表、user_version=0、含用户数据），分别在三处
PRAGMA user_version 语句上注入中断，再验证重入结果；不接触真实数据目录。

用法（仓库根）：

    .venv\\Scripts\\python.exe scripts\\p0\\migrate_drill.py
    .venv\\Scripts\\python.exe scripts\\p0\\migrate_drill.py --json docs/reports/refactor/MIGRATION_DRILL.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

FAULT_POINTS = (
    "PRAGMA user_version = 1",
    "PRAGMA user_version = 2",
    "PRAGMA user_version = 3",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="p0-migrate-drill")
    parser.add_argument("--json", default="", help="把结果写到该路径")
    args = parser.parse_args(argv)

    from tests.fixtures.migration_seed import (
        build_legacy_database,
        release,
        run_migration_drill,
    )

    rows = []
    failures = 0
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(
        prefix="xmod-p0-migrate-", ignore_cleanup_errors=True
    ) as tmpdir:
        for index, fault_sql in enumerate(FAULT_POINTS):
            db_path = os.path.join(tmpdir, f"legacy-{index}.db")
            legacy = build_legacy_database(db_path)
            result = run_migration_drill(db_path, fault_sql)
            release({"store": legacy.get("store")})
            result["legacy_user_version"] = legacy["user_version"]
            rows.append(result)
            if not (
                result["interrupted"]
                and result["user_data_unchanged"]
                and result["integrity_ok"]
                and result["final_version"] == result["target_version"]
            ):
                failures += 1

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        "fault_points": len(FAULT_POINTS),
        "failures": failures,
        "runs": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
