# -*- coding: utf-8 -*-
"""P5-03：完整迁移副本演练（只在临时目录，不碰真实用户库）。

两段场景 × 两个维度：

1. **正常迁移**：V1 多书库、v7 重复对白库各跑一遍真实入口
   （CharacterStore.init_db → 补列 → migrate 到 CURRENT_VERSION），
   对比迁移前后的人工数据投影，核对完整性/外键/数量/关键字段。
2. **逐迁移点中断再执行**：对每一个 PRAGMA user_version = N 注入进程中断，
   再用真实入口重入，确认能补齐到目标版本且用户数据不变。

产物：JSON（默认 dist/migration/migration-acceptance.json），含未映射清单。

用法::

    python scripts/p5/migrate_acceptance.py
    python scripts/p5/migrate_acceptance.py --json docs/reports/refactor/MIGRATION_ACCEPTANCE.json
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
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from tests.fixtures.migration_scenarios import (  # noqa: E402
    build_v1_multibook,
    build_v7_duplicates,
    legacy_revisions,
    snapshot,
    unmapped,
)
from tests.fixtures.migration_seed import FaultyConnection  # noqa: E402

BUILDERS = {"v1": build_v1_multibook, "v7": build_v7_duplicates}
START_VERSION = {"v1": 0, "v7": 7}


def migrate_real(db_path: str) -> int:
    """走应用真实入口：补 init_db 列 + 跑 migrate，返回最终 user_version。"""
    from character_engine.character_store import CharacterStore

    store = CharacterStore(db_path)
    try:
        store.init_db()
        return int(store._connect().execute("PRAGMA user_version").fetchone()[0])
    finally:
        store.close()


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def scenario_checks(kind: str, db_path: str, before: dict, ctx: dict) -> dict[str, Any]:
    from storage.backup import check_database
    from storage.migrations import CURRENT_VERSION

    after = snapshot(db_path, kind)
    check = check_database(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        checks: list[dict[str, Any]] = []

        def record(name: str, ok: bool, detail: Any = "") -> None:
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        record("迁移到目标版本", version == CURRENT_VERSION, version)
        record("完整性检查通过", check["ok"], check.get("errors", ""))
        record(
            "无外键违规",
            len(check["foreign_key_violations"]) == 0,
            len(check["foreign_key_violations"]),
        )
        record("用户数据投影不变", before == after, {
            table: {"before": before[table], "after": after[table]}
            for table in before
            if before[table] != after.get(table)
        })

        if kind == "v1":
            revisions = legacy_revisions(db_path)
            record("每本书登记 legacy 修订", len(revisions) == len(ctx["books"]), len(revisions))
            record(
                "legacy 修订来源标记",
                all(item["revision_kind"] == "legacy" for item in revisions),
                sorted({item["revision_kind"] for item in revisions}),
            )
            by_book = {item["book_id"]: item for item in revisions}
            missing = by_book.get(ctx["missing_file_book"])
            record(
                "源文件缺失：不伪造哈希",
                missing is not None
                and missing["source_hash"] is None
                and int(missing["source_hash_verified"]) == 0,
                missing,
            )
            verified_ok = True
            for book_id, path in ctx["files"].items():
                if book_id == ctx["missing_file_book"]:
                    continue
                item = by_book.get(book_id)
                if item is None or item["source_hash"] != _sha256(path) or int(item["source_hash_verified"]) != 1:
                    verified_ok = False
            record("源文件存在：哈希已核对", verified_ok, "")
            positions = {
                row[0]: row[1]
                for row in conn.execute("SELECT id, position FROM books")
            }
            record("阅读进度保留", positions == ctx["books"], positions)
        else:
            duplicate = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT id), COUNT(DISTINCT start_offset)"
                " FROM segments WHERE text = ?",
                (ctx["duplicate_text"],),
            ).fetchone()
            record(
                "重复对白仍是两段（不按文本合并）",
                duplicate[0] == 2 and duplicate[1] == 2 and duplicate[2] == 2,
                list(duplicate),
            )
            record(
                "人工覆盖行保留",
                conn.execute(
                    "SELECT COUNT(*) FROM manual_overrides WHERE target_id = ?",
                    (ctx["manual_override"],),
                ).fetchone()[0] == 1,
                ctx["manual_override"],
            )
            record(
                "待确认映射保留",
                conn.execute(
                    "SELECT COUNT(*) FROM revision_mapping_pending WHERE from_ref = ?",
                    (ctx["pending_ref"],),
                ).fetchone()[0] == 1,
                ctx["pending_ref"],
            )
            record(
                "旧分析结果保留",
                conn.execute(
                    "SELECT COUNT(*) FROM analysis_results WHERE book_id = ?",
                    (ctx["book"],),
                ).fetchone()[0] == 1,
                ctx["book"],
            )
            record(
                "不伪造规范修订",
                conn.execute("SELECT COUNT(*) FROM revision_text").fetchone()[0] == 0
                and conn.execute(
                    "SELECT COUNT(*) FROM revision_segments"
                ).fetchone()[0] == 0,
                "",
            )
            reading = conn.execute(
                "SELECT reading_revision_id FROM books WHERE id = ?", (ctx["book"],)
            ).fetchone()[0]
            record("读侧修订不被自动切换", reading is None, reading)
            positions = {
                row[0]: row[1] for row in conn.execute("SELECT id, position FROM books")
            }
            record("阅读进度保留", positions == ctx["positions"], positions)
            report_unmapped = unmapped(db_path)
            record(
                "未映射清单可查询",
                len(report_unmapped["segments"]) == 1
                and len(report_unmapped["pending"]) == 1,
                {k: len(v) for k, v in report_unmapped.items()},
            )

        return {
            "ok": all(item["ok"] for item in checks),
            "version": version,
            "checks": checks,
            "before": before,
            "after": after,
            "integrity": check,
            "unmapped": unmapped(db_path),
            "revisions": legacy_revisions(db_path),
        }
    finally:
        conn.close()


def normal_run(kind: str, workdir: Path) -> dict[str, Any]:
    db_path = str(workdir / f"{kind}-normal.db")
    ctx = BUILDERS[kind](db_path)
    before = snapshot(db_path, kind)
    final_version = migrate_real(db_path)
    result = scenario_checks(kind, db_path, before, ctx)
    result["final_version"] = final_version
    result["seed_version"] = ctx["user_version"]
    return result


def fault_matrix(kind: str, workdir: Path) -> dict[str, Any]:
    from storage.backup import check_database
    from storage.migrations import CURRENT_VERSION

    needles = [
        f"PRAGMA user_version = {version}"
        for version in range(START_VERSION[kind] + 1, CURRENT_VERSION + 1)
    ]
    runs = []
    failures = 0
    for index, needle in enumerate(needles):
        db_path = str(workdir / f"{kind}-fault-{index}.db")
        ctx = BUILDERS[kind](db_path)
        before = snapshot(db_path, kind)

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        faulty = FaultyConnection(conn, needle)
        interrupted = False
        try:
            from storage.migrations import migrate

            migrate(faulty)
        except RuntimeError:
            interrupted = True
        finally:
            conn.close()

        final_version = migrate_real(db_path)
        after = snapshot(db_path, kind)
        check = check_database(db_path)
        ok = (
            interrupted
            and final_version == CURRENT_VERSION
            and before == after
            and check["ok"]
        )
        if not ok:
            failures += 1
        runs.append(
            {
                "fault": needle,
                "interrupted": interrupted,
                "final_version": final_version,
                "user_data_unchanged": before == after,
                "integrity_ok": check["ok"],
                "foreign_key_violations": len(check["foreign_key_violations"]),
                "ok": ok,
            }
        )
    return {"total": len(runs), "failures": failures, "runs": runs}


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-03 迁移副本演练")
    parser.add_argument(
        "--json", default=str(REPO_ROOT / "dist" / "migration" / "migration-acceptance.json")
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    started = time.perf_counter()
    payload: dict[str, Any] = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "scenarios": {},
        "faults": {},
    }
    with tempfile.TemporaryDirectory(prefix="xmod-p5-migrate-", ignore_cleanup_errors=True) as tmp:
        workdir = Path(tmp)
        for kind in ("v1", "v7"):
            payload["scenarios"][kind] = normal_run(kind, workdir)
            payload["faults"][kind] = fault_matrix(kind, workdir)

    payload["elapsedSeconds"] = round(time.perf_counter() - started, 2)
    payload["ok"] = (
        all(item["ok"] for item in payload["scenarios"].values())
        and all(item["failures"] == 0 for item in payload["faults"].values())
    )
    target = Path(args.json)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": payload["ok"],
                "report": str(target.resolve()),
                "scenarios": {
                    kind: {"ok": item["ok"], "version": item["version"]}
                    for kind, item in payload["scenarios"].items()
                },
                "faults": {
                    kind: {"total": item["total"], "failures": item["failures"]}
                    for kind, item in payload["faults"].items()
                },
                "elapsedSeconds": payload["elapsedSeconds"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
