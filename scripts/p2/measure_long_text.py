# -*- coding: utf-8 -*-
"""P2-07：百万字规范修订读取测量（对照 P0 基线的同一组指标）。

测两件事：

1. 规范修订路径（reading_revision_id 指向 canonical）在百万字样本上的冷/热
   章节读取：耗时、SQL 语句数、峰值内存、原文读取次数（必须为 0）；
2. 同一份文本的 legacy 路径对照：每次 open_book 重新读文件并解析，用来量化
   「按章读取」到底省掉了什么。

全程临时数据目录，不读真实用户库、不发起网络请求。

用法（仓库根）::

    .venv\Scripts\python.exe scripts\p2\measure_long_text.py --json docs/reports/refactor/P2_LONG_TEXT.json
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
BOOK_ID = "long-book"
_COUNTER = {"sql": 0, "file_reads": 0}
_ORIG_CONNECT = sqlite3.connect


@contextlib.contextmanager
def count_sql():
    _COUNTER["sql"] = 0
    yield _COUNTER


@contextlib.contextmanager
def count_file_reads():
    from text_processor import encoding

    _COUNTER["file_reads"] = 0
    original = encoding.load

    def load(path, *args, **kwargs):
        _COUNTER["file_reads"] += 1
        return original(path, *args, **kwargs)

    encoding.load = load
    try:
        yield _COUNTER
    finally:
        encoding.load = original


def install_sql_counter() -> None:
    def connect(*args, **kwargs):
        conn = _ORIG_CONNECT(*args, **kwargs)
        conn.set_trace_callback(
            lambda _statement: _COUNTER.__setitem__("sql", _COUNTER["sql"] + 1)
        )
        return conn

    sqlite3.connect = connect


def _stats(samples: list[float]) -> dict:
    return {
        "count": len(samples),
        "min_ms": round(min(samples), 2),
        "median_ms": round(statistics.median(samples), 2),
        "max_ms": round(max(samples), 2),
    }


def _build_store(directory: str, text: str, *, canonical_path: bool) -> dict:
    from character_engine.character_store import CharacterStore
    from services.analysis_service import parse_book_text
    from storage.repository import AnalysisRepository
    from text_processor import canonical

    db_path = os.path.join(directory, "store.db")
    filepath = os.path.join(directory, "book.txt")
    with open(filepath, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)

    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    store.add_book(BOOK_ID, "百万字样本", filepath)

    timings: dict = {}
    if canonical_path:
        start = time.perf_counter()
        document = canonical.parse(text)
        timings["canonical_parse_ms"] = round((time.perf_counter() - start) * 1000, 2)
        start = time.perf_counter()
        result = repo.sync_canonical_revision(BOOK_ID, document)
        timings["canonical_sync_ms"] = round((time.perf_counter() - start) * 1000, 2)
        timings["revision"] = result
        timings["paragraphs"] = result["structure"]["paragraphs"]
        timings["segments"] = result["structure"]["segments"]
    else:
        start = time.perf_counter()
        chapters = parse_book_text(text)
        timings["legacy_parse_ms"] = round((time.perf_counter() - start) * 1000, 2)
        start = time.perf_counter()
        repo.sync_book_structure(BOOK_ID, chapters)
        timings["legacy_sync_ms"] = round((time.perf_counter() - start) * 1000, 2)
        timings["chapters"] = len(chapters)
        timings["paragraphs"] = sum(len(c["paragraphs"]) for c in chapters)
    return {"store": store, "repo": repo, "db_path": db_path, "filepath": filepath, "timings": timings}


def _measure_service(deps, total_chapters: int, repeats: int) -> dict:
    from server.reader_service import ReaderService

    service = ReaderService(deps)
    result: dict = {}

    tracemalloc.start()
    with count_sql(), count_file_reads():
        start = time.perf_counter()
        chapters = service.chapter_titles(BOOK_ID)
        cold_ms = (time.perf_counter() - start) * 1000
        cold_sql = _COUNTER["sql"]
        cold_reads = _COUNTER["file_reads"]
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    result["chapter_titles_cold"] = {
        "ms": round(cold_ms, 2),
        "sql": cold_sql,
        "file_reads": cold_reads,
        "chapters": len(chapters),
        "peak_kb": round(peak / 1024, 1),
    }

    warm: list[float] = []
    warm_sql: list[int] = []
    warm_reads: list[int] = []
    for _ in range(repeats):
        with count_sql(), count_file_reads():
            start = time.perf_counter()
            service.chapter_titles(BOOK_ID)
            warm.append((time.perf_counter() - start) * 1000)
            warm_sql.append(_COUNTER["sql"])
            warm_reads.append(_COUNTER["file_reads"])
    result["chapter_titles_warm"] = {
        **_stats(warm),
        "sql_median": int(statistics.median(warm_sql)),
        "file_reads_per_call": int(statistics.median(warm_reads)),
    }

    samples = []
    for chapter_index in sorted({0, 1, total_chapters // 2, total_chapters - 1}):
        tracemalloc.start()
        with count_sql(), count_file_reads():
            start = time.perf_counter()
            view = service.build_chapter_view(BOOK_ID, chapter_index)
            elapsed = (time.perf_counter() - start) * 1000
            sql_count = _COUNTER["sql"]
            reads = _COUNTER["file_reads"]
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        samples.append(
            {
                "chapter_index": chapter_index,
                "paragraphs": len(view["paragraphs"]),
                "ms": round(elapsed, 2),
                "sql": sql_count,
                "file_reads": reads,
                "peak_kb": round(peak / 1024, 1),
            }
        )
    result["chapter_views"] = samples

    sequential = sorted({0, 1, 2, 3, 4, total_chapters // 2, total_chapters - 1})
    sequential = [i for i in sequential if 0 <= i < total_chapters]
    per_chapter: list[float] = []
    sql_per_chapter: list[int] = []
    with count_file_reads():
        total_start = time.perf_counter()
        for chapter_index in sequential:
            with count_sql():
                start = time.perf_counter()
                service.build_chapter_view(BOOK_ID, chapter_index)
                per_chapter.append((time.perf_counter() - start) * 1000)
                sql_per_chapter.append(_COUNTER["sql"])
        total_ms = (time.perf_counter() - total_start) * 1000
        reads = _COUNTER["file_reads"]
    result["sequential"] = {
        "chapters": len(sequential),
        "total_ms": round(total_ms, 2),
        "per_chapter_ms": round(total_ms / max(1, len(sequential)), 2),
        "sql_total": sum(sql_per_chapter),
        "sql_per_chapter": round(sum(sql_per_chapter) / max(1, len(sequential)), 2),
        "file_reads": reads,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="p2-measure-long-text")
    parser.add_argument("--chars", type=int, default=1_000_000, help="合成样本总字数")
    parser.add_argument("--chapter-chars", type=int, default=2000, help="每章字数")
    parser.add_argument("--repeat", type=int, default=3, help="热路径重复次数")
    parser.add_argument("--json", default="", help="原始结果写出路径")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="xmod-p2-long-", ignore_cleanup_errors=True) as tmpdir:
        os.environ["XMOD_AAE_DATA_DIR"] = os.path.join(tmpdir, "app-data")
        sys.path.insert(0, REPO_ROOT)
        sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

        install_sql_counter()

        from tests.fixtures import corpus
        from server.deps import init_deps

        # 默认样本每段都带「第N章第M段。」前缀，会命中章节标题正则，把
        # 500 章拆成两万多章；这里换成不带该前缀的真实分章文本。
        text = corpus.synthetic_novel(
            total_chars=args.chars,
            chapter_chars=args.chapter_chars,
            paragraph_template=(
                "他沿着长堤往前走，风把衣角吹得猎猎作响。“再远一点就到了。”\n\n"
            ),
        )
        # 内容门槛要在同一份样本上可验证：加一段序言和一个 2 字短段。
        text = "残卷序言\n\n" + text.replace(
            "第2章 长卷", "第2章 长卷\n\n嗯。\n\n", 1
        )
        report: dict = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "python": sys.version.split()[0],
            "sample": {
                "chars": len(text),
                "bytes": len(text.encode("utf-8")),
                "chapters": text.count("章 长卷"),
            },
            "repeat": args.repeat,
        }

        canonical_dir = os.path.join(tmpdir, "canonical")
        legacy_dir = os.path.join(tmpdir, "legacy")
        os.makedirs(canonical_dir, exist_ok=True)
        os.makedirs(legacy_dir, exist_ok=True)

        canonical_store = _build_store(canonical_dir, text, canonical_path=True)
        report["canonical_build"] = canonical_store["timings"]
        canonical_deps = init_deps(
            db_path=canonical_store["db_path"],
            cache_dir=os.path.join(canonical_dir, "cache"),
            store=canonical_store["store"],
        )
        with count_sql(), count_file_reads():
            total_chapters = canonical_store["repo"]._rows(
                "SELECT COUNT(*) AS n FROM revision_chapters WHERE revision_id = ?",
                (canonical_store["timings"]["revision"]["revision_id"],),
            )[0]["n"]
        report["canonical_reads"] = _measure_service(
            canonical_deps, int(total_chapters), args.repeat
        )

        legacy_store = _build_store(legacy_dir, text, canonical_path=False)
        report["legacy_build"] = legacy_store["timings"]
        legacy_deps = init_deps(
            db_path=legacy_store["db_path"],
            cache_dir=os.path.join(legacy_dir, "cache"),
            store=legacy_store["store"],
        )
        report["legacy_reads"] = _measure_service(
            legacy_deps, int(legacy_store["timings"]["chapters"]), args.repeat
        )

        # 内容门槛：规范修订的章节区间必须无缝隙铺满全文
        from text_processor import canonical as canonical_parser

        document = canonical_parser.parse(text)
        rebuilt = "".join(document.text_of(section.span) for section in document.sections)
        report["content_gate"] = {
            "reconstruct_matches": rebuilt == document.text,
            "sections": len(document.sections),
            "short_paragraphs_kept": sum(
                1
                for _, paragraph in document.iter_paragraphs()
                if len(paragraph.text(document)) < 5
            ),
        }

        for item in (canonical_store, legacy_store):
            item["repo"].close()
            item["store"].close()

        payload = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json:
            with open(args.json, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload + "\n")
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
