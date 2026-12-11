# -*- coding: utf-8 -*-
"""P6-02：结构化检索 vs 混合检索（结构化 + 语义重排）对照评测。

样本见 tests/fixtures/vector_cases.py：三条长距离证据被 90 条同质旁白记忆挤出
结构化窗口（前 50 条），外加跨书/后章/旧计划/stale 四种诱饵。

指标：证据召回（注入清单里是否出现该证据）、诱饵泄漏（必须为 0）、注入行数、
单次检索延迟、embedding 调用数与索引规模。全程本地、不调 LLM。

用法（仓库根）::

    .venv\Scripts\python.exe scripts\p6\eval_vector_retrieval.py --json docs/reports/refactor/P6_02_VECTOR_RETRIEVAL.json
    .venv\Scripts\python.exe scripts\p6\eval_vector_retrieval.py --embedder hash   # 无 Ollama 时的确定性冒烟
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
SRC = os.path.join(REPO_ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def build_embedder(kind: str):
    if kind == "hash":
        from tests.fixtures.vector_cases import HashEmbedder

        return HashEmbedder()
    from analysis_pipeline.vector_index import OllamaEmbedder

    return OllamaEmbedder(model="bge-m3:latest")


def run_cases(ctx, *, semantic_factory, semantic_limit: int = 6) -> dict:
    from analysis_pipeline.memory_manager import MemoryManager
    from analysis_pipeline.models import NarrativeState
    from analysis_pipeline.retrieval import ScopedRetrieval
    from tests.fixtures import vector_cases as vc

    repo = ctx["repo"]
    mm = MemoryManager(repo, ctx["book_id"], active_character_limit=20, wake_window=5)
    retrieval = ScopedRetrieval(repo)

    def lines_for(case, semantic):
        chunk = vc.query_chunk(case["query_seq"], case["query"])
        scope = vc.scope_for(ctx, case["query_seq"])
        started = time.perf_counter()
        snapshot = mm.retrieve(chunk, NarrativeState(), [], scope, semantic=semantic)
        elapsed = (time.perf_counter() - started) * 1000.0
        return list(snapshot.retrieved_memory), elapsed, scope

    def row_ids(scope, case, semantic):
        """注入清单背后的候选行 id——诱饵泄漏必须按 id 判定（诱饵正文与证据同文）。"""
        if semantic is None:
            rows = retrieval.memory_items(scope, limit=50)
        else:
            rows = retrieval.memory_items_hybrid(
                scope,
                semantic=semantic,
                query_text=case["query"],
                semantic_limit=semantic_limit,
            )
        return {int(row["id"]) for row in rows}

    structured = {}
    for case in vc.CASES:
        lines, elapsed, scope = lines_for(case, None)
        structured[case["name"]] = {
            "lines": lines,
            "ms": elapsed,
            "hit": any(case["gold"] in line for line in lines),
            "ids": row_ids(scope, case, None),
        }

    semantic = semantic_factory()
    hybrid = {}
    for case in vc.CASES:
        lines, elapsed, scope = lines_for(case, semantic)
        base = structured[case["name"]]
        hybrid[case["name"]] = {
            "lines": lines,
            "ms": elapsed,
            "hit": any(case["gold"] in line for line in lines),
            "ids": row_ids(scope, case, semantic),
            "structured_lines_kept": sum(1 for line in base["lines"] if line in lines),
        }

    decoys = []
    for decoy in vc.DECOYS:
        case = next(c for c in vc.CASES if c["name"] == decoy["case"])
        decoy_id = ctx["decoy_ids"][decoy["name"]]
        decoys.append(
            {
                "name": decoy["name"],
                "kind": decoy["kind"],
                "leaked_structured": decoy_id in structured[case["name"]]["ids"],
                "leaked_hybrid": decoy_id in hybrid[case["name"]]["ids"],
            }
        )

    return {
        "cases": [
            {
                "name": case["name"],
                "query_seq": case["query_seq"],
                "gold_seq": case["gold_seq"],
                "structured": {
                    "hit": structured[case["name"]]["hit"],
                    "lines": len(structured[case["name"]]["lines"]),
                    "ms": round(structured[case["name"]]["ms"], 3),
                },
                "hybrid": {
                    "hit": hybrid[case["name"]]["hit"],
                    "lines": len(hybrid[case["name"]]["lines"]),
                    "ms": round(hybrid[case["name"]]["ms"], 3),
                    "structured_lines_kept": hybrid[case["name"]]["structured_lines_kept"],
                },
            }
            for case in vc.CASES
        ],
        "decoys": decoys,
        "structured_recall": sum(1 for c in vc.CASES if structured[c["name"]]["hit"]) / len(vc.CASES),
        "hybrid_recall": sum(1 for c in vc.CASES if hybrid[c["name"]]["hit"]) / len(vc.CASES),
        "structured_ms_median": round(
            statistics.median([structured[c["name"]]["ms"] for c in vc.CASES]), 3
        ),
        "hybrid_ms_median": round(
            statistics.median([hybrid[c["name"]]["ms"] for c in vc.CASES]), 3
        ),
        "structured_lines_retained": [
            hybrid[c["name"]]["structured_lines_kept"] for c in vc.CASES
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="P6-02 检索对照评测")
    parser.add_argument("--embedder", choices=("ollama", "hash"), default="ollama")
    parser.add_argument("--fillers", type=int, default=90)
    parser.add_argument("--semantic-limit", type=int, default=6)
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    from analysis_pipeline import vector_index
    from analysis_pipeline.retrieval import ScopedRetrieval
    from tests.fixtures import vector_cases as vc

    tmp = tempfile.mkdtemp(prefix="xmod-p6-02-")
    os.environ["XMOD_AAE_DATA_DIR"] = tmp
    ctx = vc.build_store(os.path.join(tmp, "vector.db"), fillers=args.fillers)
    repo = ctx["repo"]
    try:
        # 索引覆盖本书当前计划的全部候选（不含任何查询块位置限制）。
        from analysis_pipeline.retrieval import RetrievalScope

        max_scope = RetrievalScope(
            ctx["book_id"], ctx["revision_id"], ctx["plan_id"], 2, 10_000
        )
        rows = ScopedRetrieval(repo).memory_items(max_scope, limit=None)

        embedder = build_embedder(args.embedder)
        started = time.perf_counter()
        index = vector_index.VectorIndex.build(
            book_id=ctx["book_id"],
            revision_id=ctx["revision_id"],
            chunk_plan_id=ctx["plan_id"],
            rows=rows,
            embedder=embedder,
        )
        build_ms = (time.perf_counter() - started) * 1000.0
        path = os.path.join(tmp, "index.json")
        index.save(path)
        index_kb = round(os.path.getsize(path) / 1024.0, 1)

        def factory():
            return vector_index.SemanticRecall(index=index, embedder=embedder)

        build_calls = getattr(embedder, "calls", 0)
        # 单次混合检索的 embedding 调用数（1 次：把当前块正文嵌入）。
        probe = vector_index.SemanticRecall(index=index, embedder=embedder)
        probe_case = vc.CASES[0]
        before_calls = getattr(embedder, "calls", 0)
        ScopedRetrieval(repo).memory_items_hybrid(
            vc.scope_for(ctx, probe_case["query_seq"]),
            semantic=probe,
            query_text=probe_case["query"],
            semantic_limit=args.semantic_limit,
        )
        per_query_calls = getattr(embedder, "calls", 0) - before_calls
        result = run_cases(
            ctx, semantic_factory=factory, semantic_limit=args.semantic_limit
        )
        query_calls = getattr(embedder, "calls", 0) - before_calls

        report = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "embedder": embedder.model,
            "dim": index.dim,
            "fillers": args.fillers,
            "semantic_limit": args.semantic_limit,
            "index": {
                "items": len(index.vectors),
                "candidates": len(rows),
                "build_ms": round(build_ms, 1),
                "size_kb": index_kb,
                "embed_calls": build_calls,
                "embed_items": len(index.vectors),
            },
            "cost": {
                "provider": "local-ollama" if args.embedder == "ollama" else "in-process",
                "per_query_embed_calls": per_query_calls,
                "eval_total_query_calls": query_calls,
                "note": (
                    "本地模型，无外部计费；每次评测做两次检索（注入 + 诱饵审计），"
                    "故 eval_total_query_calls = 2 x 用例数"
                ),
            },
            "results": result,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.json:
            target = args.json if os.path.isabs(args.json) else os.path.join(REPO_ROOT, args.json)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
            print("[written] " + target, file=sys.stderr)
    finally:
        repo.close()
        ctx["store"].close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
