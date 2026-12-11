# -*- coding: utf-8 -*-
"""P6-01：重分析收敛的对照测量（确定性桩模型，不联网、不读真实库）。

三组对照，同一本合成书、同一份桩应答：

conservative  关闭收敛：命中块之后按时序全部重跑（P2-06 的行为）
converged     开启收敛：下游块输入未变，提前收束
changed       开启收敛，但本次应答会新建角色（下游输入变了，必须不收敛）

指标：重跑块数、复用量、模型调用数、耗时、SQL 语句数。

用法（仓库根）::

    .venv\Scripts\python.exe scripts\p6\measure_convergence.py --json docs/reports/refactor/P6_01_CONVERGENCE.json
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import sqlite3
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
SRC = os.path.join(REPO_ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

_SEGMENT_LINE_RE = re.compile("【对话(\\d+)】→ segment_id: (\\S+)")
_CALLS = {"llm": 0, "sql": 0}
_ORIG_CONNECT = sqlite3.connect


@contextlib.contextmanager
def _stub_llm(*, new_character: str | None = None):
    """按【对白清单】逐条回「未知」；给 new_character 时全部归到该新角色。"""
    import character_engine.llm_analyzer as analyzer_mod

    def fake_post(url, json=None, headers=None, timeout=None):
        _CALLS["llm"] += 1
        messages = json["messages"]
        user = next(m["content"] for m in messages if m["role"] == "user")
        segment_ids = []
        for line in user.splitlines():
            found = _SEGMENT_LINE_RE.match(line.strip())
            if found:
                segment_ids.append(found.group(2))
        if new_character:
            dialogues = [
                {
                    "segment_id": seg_id,
                    "speaker_name": new_character,
                    "confidence": 0.95,
                    "speaker_id": "",
                    "tone": "平静",
                }
                for seg_id in segment_ids
            ]
            new_chars = [
                {
                    "name": new_character,
                    "aliases": [new_character + "哥"],
                    "role_type": "配角",
                }
            ]
        else:
            dialogues = [
                {
                    "segment_id": seg_id,
                    "speaker_name": "未知",
                    "confidence": 0.1,
                    "speaker_id": "",
                    "tone": "",
                }
                for seg_id in segment_ids
            ]
            new_chars = []
        payload = {
            "block_summary": "测量块",
            "scenes": [{"summary": "s", "location": "长堤", "time_context": "t"}],
            "dialogues": dialogues,
            "new_characters": new_chars,
            "character_updates": [],
            "relationship_updates": [],
            "events": [],
            "facts": [],
        }
        data = {"message": {"content": json_module.dumps(payload, ensure_ascii=False)}}

        class Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return data

        return Resp()

    original_post = analyzer_mod.httpx.post
    original_probe = analyzer_mod.LLMAnalyzer.probe_ollama
    analyzer_mod.httpx.post = fake_post
    analyzer_mod.LLMAnalyzer.probe_ollama = lambda self: True
    try:
        yield
    finally:
        analyzer_mod.httpx.post = original_post
        analyzer_mod.LLMAnalyzer.probe_ollama = original_probe


import json as json_module  # noqa: E402  (桩函数里用到)


def _install_sql_counter() -> None:
    def connect(*args, **kwargs):
        conn = _ORIG_CONNECT(*args, **kwargs)
        conn.set_trace_callback(
            lambda _statement: _CALLS.__setitem__("sql", _CALLS["sql"] + 1)
        )
        return conn

    sqlite3.connect = connect


@contextlib.contextmanager
def _counted():
    _CALLS["sql"] = 0
    _CALLS["llm"] = 0
    started = time.perf_counter()
    yield
    _CALLS["elapsed_sec"] = round(time.perf_counter() - started, 3)


def _build_book(tmp_path: str, *, total_chars: int, chapter_chars: int, chunk: int):
    from character_engine.character_store import CharacterStore
    from services.analysis_service import AnalysisService
    from storage.repository import AnalysisRepository
    from tests.fixtures.corpus import synthetic_novel

    db = os.path.join(tmp_path, "measure.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = "p6-measure"
    novel_path = os.path.join(tmp_path, "novel.txt")
    text = synthetic_novel(
        total_chars=total_chars,
        chapter_chars=chapter_chars,
        # 默认段落模板自带「第N章第M段」前缀，会命中分章正则把每段切成一章。
        paragraph_template=(
            "他沿着长堤往前走，风把衣角吹得猎猎作响。“再远一点就到了。”\n\n"
        ),
    )
    with open(novel_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    store.add_book(book_id, "P6 合成长篇", novel_path)
    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama"},
        chunk_target_size=chunk,
        chunk_min_size=max(1, chunk // 2),
        chunk_max_size=chunk * 2,
    )
    return store, repo, service, book_id, text


def _case(
    *,
    total_chars: int,
    chapter_chars: int,
    chunk: int,
    convergence: bool,
    new_character: str | None,
    target_chapter: int,
) -> dict:
    with tempfile.TemporaryDirectory() as tmp_path:
        store, repo, service, book_id, text = _build_book(
            tmp_path, total_chars=total_chars, chapter_chars=chapter_chars, chunk=chunk
        )
        try:
            with _stub_llm(), _counted():
                service.analyze_book(book_id)
            chunks = service.pipeline.build_chunks(book_id)
            first = next(c for c in chunks if c.chapter_index == target_chapter)
            with _stub_llm(new_character=new_character), _counted():
                service.reanalyze_range(
                    book_id,
                    chapter_index=target_chapter,
                    convergence=convergence,
                )
            summary = dict(service.last_run_summary)
            return {
                "convergence": convergence,
                "new_character": new_character,
                "text_chars": len(text),
                "chapters": len(repo.get_chapters(book_id)),
                "chunks_total": len(chunks),
                "target_chapter": target_chapter,
                "target_first_sequence": first.sequence,
                "planned_from_target": len(chunks) - first.sequence,
                "processed": summary.get("processed"),
                "reused": summary.get("reused"),
                "converged": summary.get("converged"),
                "converged_at": summary.get("converged_at"),
                "partial": summary.get("partial"),
                "stale": summary.get("stale"),
                "llm_calls": _CALLS["llm"],
                "sql_statements": _CALLS["sql"],
                "elapsed_sec": _CALLS["elapsed_sec"],
            }
        finally:
            repo.close()
            store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="P6-01 收敛对照测量")
    parser.add_argument("--total-chars", type=int, default=120_000)
    parser.add_argument("--chapter-chars", type=int, default=2000)
    parser.add_argument("--chunk", type=int, default=500)
    parser.add_argument("--target-chapter", type=int, default=3)
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    os.environ["XMOD_AAE_DATA_DIR"] = tempfile.mkdtemp(prefix="xmod-p6-")
    _install_sql_counter()

    common = dict(
        total_chars=args.total_chars,
        chapter_chars=args.chapter_chars,
        chunk=args.chunk,
        target_chapter=args.target_chapter,
    )
    conservative = _case(convergence=False, new_character=None, **common)
    converged = _case(convergence=True, new_character=None, **common)
    changed = _case(convergence=True, new_character="王五", **common)
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "config": {
            "total_chars": args.total_chars,
            "chapter_chars": args.chapter_chars,
            "chunk_target_size": args.chunk,
            "target_chapter": args.target_chapter,
            "llm": "确定性桩（scripts/p6/measure_convergence.py::_stub_llm）",
        },
        "cases": {
            "conservative": conservative,
            "converged": converged,
            "changed": changed,
        },
        "delta": {
            "chunks_saved": (conservative["processed"] or 0)
            - (converged["processed"] or 0),
            "llm_calls_saved": conservative["llm_calls"] - converged["llm_calls"],
            "elapsed_ratio": round(
                converged["elapsed_sec"] / conservative["elapsed_sec"], 3
            )
            if conservative["elapsed_sec"]
            else None,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        target = (
            args.json
            if os.path.isabs(args.json)
            else os.path.join(REPO_ROOT, args.json)
        )
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print("[written] " + target, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
