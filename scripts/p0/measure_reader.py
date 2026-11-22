# -*- coding: utf-8 -*-
"""P0-03 章节读取基线：冷/热 open_book 延迟、SQL 语句数、原文读取次数与峰值内存。

全程跑在临时数据目录（``XMOD_AAE_DATA_DIR``）里，使用 tests/fixtures 的
确定性小说与已分析库状态，不读取真实用户库、不发起网络请求。

用法（仓库根）::

    .venv\\Scripts\\python.exe scripts\\p0\\measure_reader.py
    .venv\\Scripts\\python\\python.exe scripts\\p0\\measure_reader.py --repeat 7 --json docs/reports/refactor/P0_READER_BASELINE.json
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_COUNTER = {"sql": 0, "file_reads": 0}
_ORIG_CONNECT = sqlite3.connect


@contextlib.contextmanager
def count_sql():
    """统计上下文内的 SQL 语句数。

    通过包装 :func:`sqlite3.connect` 给每个新连接挂 trace 回调实现——
    :class:`sqlite3.Connection` 是不可变类型，无法直接替换 ``execute``。
    """
    _COUNTER["sql"] = 0
    yield _COUNTER


@contextlib.contextmanager
def count_file_reads():
    """统计原文文件读取次数（text_processor.encoding.load）。"""
    from text_processor import encoding

    _COUNTER["file_reads"] = 0
    orig_load = encoding.load

    def load(path, *args, **kwargs):
        _COUNTER["file_reads"] += 1
        return orig_load(path, *args, **kwargs)

    encoding.load = load
    try:
        yield _COUNTER
    finally:
        encoding.load = orig_load


def install_sql_counter() -> None:
    """让此后建立的每个 SQLite 连接都把语句计入 _COUNTER。"""

    def connect(*args, **kwargs):
        conn = _ORIG_CONNECT(*args, **kwargs)
        conn.set_trace_callback(lambda _statement: _COUNTER.__setitem__(
            "sql", _COUNTER["sql"] + 1
        ))
        return conn

    sqlite3.connect = connect


def _stats(samples: list[float]) -> dict:
    return {
        "count": len(samples),
        "min_ms": round(min(samples), 2),
        "median_ms": round(statistics.median(samples), 2),
        "max_ms": round(max(samples), 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="p0-measure-reader")
    parser.add_argument("--repeat", type=int, default=5, help="热路径重复次数")
    parser.add_argument("--json", default="", help="把原始结果写到该路径")
    parser.add_argument(
        "--db", default="", help="改为测量已有的库（如 P0-04 种子库），默认用 fixture 种子"
    )
    parser.add_argument("--book-id", default="", help="配合 --db 指定书 id")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(
        prefix="xmod-p0-reader-", ignore_cleanup_errors=True
    ) as tmpdir:
        os.environ["XMOD_AAE_DATA_DIR"] = os.path.join(tmpdir, "app-data")
        sys.path.insert(0, REPO_ROOT)
        sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

        install_sql_counter()

        from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store
        from server.deps import init_deps
        from server.reader_service import ReaderService

        ctx: dict = {}
        if args.db:
            # 测已有库（P0-04 种子库、迁移演练库）：同一套指标，不同数据规模
            from character_engine.character_store import CharacterStore

            db_path = os.path.abspath(args.db)
            book_id = args.book_id or BOOK_ID
            store = CharacterStore(db_path)
            store.init_db()
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(
                    "SELECT filepath FROM books WHERE id = ?", (book_id,)
                ).fetchone()
            finally:
                conn.close()
            if row is None:
                raise SystemExit(f"库 {db_path} 中没有书 {book_id}")
            filepath = row["filepath"]
            source = "provided-db"
            conn = sqlite3.connect(db_path)
            try:
                total_chapters = conn.execute(
                    "SELECT COUNT(*) FROM chapters WHERE book_id = ?", (book_id,)
                ).fetchone()[0]
            finally:
                conn.close()
        else:
            db_path = os.path.join(tmpdir, "store.db")
            ctx = seed_analyzed_store(db_path, tmpdir)
            store = ctx["store"]
            book_id = BOOK_ID
            filepath = ctx["filepath"]
            source = "fixture-seed"
            total_chapters = len(ctx["chapters"])

        deps = init_deps(
            db_path=db_path,
            cache_dir=os.path.join(tmpdir, "cache"),
            store=store,
        )
        service = ReaderService(deps)

        fixture_info = {
            "book_id": book_id,
            "source": source,
            "chapters": total_chapters,
            "file_bytes": os.path.getsize(filepath) if os.path.exists(filepath) else 0,
            "db_bytes": os.path.getsize(db_path),
        }
        if ctx.get("chapters"):
            fixture_info["text_chars"] = sum(len(c["content"]) for c in ctx["chapters"])

        result: dict = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "python": sys.version.split()[0],
            "fixture": fixture_info,
            "repeat": args.repeat,
        }

        # 冷启动：进程内第一次 open_book
        with count_sql(), count_file_reads():
            start = time.perf_counter()
            data = service.open_book(book_id)
            cold_ms = (time.perf_counter() - start) * 1000
            cold_sql = _COUNTER["sql"]
            cold_reads = _COUNTER["file_reads"]
        result["open_book_cold"] = {
            "ms": round(cold_ms, 2),
            "sql_statements": cold_sql,
            "file_reads": cold_reads,
            "chapters": len(data.chapters),
        }

        # 热路径：同一进程内重复 open_book
        warm_ms: list[float] = []
        warm_sql: list[int] = []
        warm_reads: list[int] = []
        for _ in range(args.repeat):
            with count_sql(), count_file_reads():
                start = time.perf_counter()
                service.open_book(book_id)
                warm_ms.append((time.perf_counter() - start) * 1000)
                warm_sql.append(_COUNTER["sql"])
                warm_reads.append(_COUNTER["file_reads"])
        result["open_book_warm"] = {
            **_stats(warm_ms),
            "sql_statements_median": int(statistics.median(warm_sql)),
            "file_reads_per_call": int(statistics.median(warm_reads)),
        }

        # 单章视图：首章 / 次章 / 末章，含 SQL 数与峰值内存
        chapter_rows = []
        for chapter_index in sorted({0, 1, total_chapters - 1}):
            tracemalloc.start()
            with count_sql():
                start = time.perf_counter()
                view = service.build_chapter_view(book_id, chapter_index)
                elapsed = (time.perf_counter() - start) * 1000
                sql_count = _COUNTER["sql"]
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            chapter_rows.append(
                {
                    "chapter_index": chapter_index,
                    "paragraphs": len(view["paragraphs"]),
                    "chunks": len(view["chunks"]),
                    "ms": round(elapsed, 2),
                    "sql_statements": sql_count,
                    "peak_kb": round(peak / 1024, 1),
                }
            )
        result["chapter_view"] = chapter_rows

        # 顺序读完全书（模拟连续播放预取）
        with count_sql():
            start = time.perf_counter()
            for index in range(total_chapters):
                service.build_chapter_view(book_id, index)
            total_ms = (time.perf_counter() - start) * 1000
            full_sql = _COUNTER["sql"]
        result["full_book_sequential"] = {
            "chapters": total_chapters,
            "total_ms": round(total_ms, 1),
            "per_chapter_ms": round(total_ms / total_chapters, 2),
            "sql_statements": full_sql,
            "sql_per_chapter": round(full_sql / total_chapters, 1),
        }

        for closer in (getattr(deps, "analysis_repo", None), ctx.get("store"), getattr(deps, "store", None)):
            try:
                if closer is not None:
                    closer.close()
            except Exception:
                pass

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.json:
        target = args.json if os.path.isabs(args.json) else os.path.join(REPO_ROOT, args.json)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        print(f"\n原始数据已写入 {target}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
