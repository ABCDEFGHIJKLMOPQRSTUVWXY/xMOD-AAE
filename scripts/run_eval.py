# -*- coding: utf-8 -*-
"""V2 分析评估脚本（参考文档 §30、§31；M4 起）。

用法（仓库根目录，venv python）::

    python scripts/run_eval.py
    python scripts/run_eval.py --limit-chapters 5
    python scripts/run_eval.py --book "小说.txt" --llm-mode cloud \
        --llm-endpoint https://api.deepseek.com/v1/chat/completions \
        --llm-api-key $DEEPSEEK_API_KEY --llm-model deepseek-chat

默认 --book test-novel-a（固定测试小说 A，输出 §30 全套指标）；
对任意 txt 运行仅输出统计信息（无 ground truth 指标）。
输出为 ``key = value`` 可解析格式；LLM 配置缺省读取
XMOD_LLM_MODE / XMOD_LLM_ENDPOINT / XMOD_LLM_API_KEY / XMOD_LLM_MODEL 环境变量。
"""
import argparse
import json
import os
import sys
import tempfile
import time
import uuid

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))

# ── §30 指标门禁 ────────────────────────────────────────────────────
# 语义：FLOOR 类指标「越高越好」，须 >= 阈值；CEILING 类「越低越好」，须 <= 阈值。
# dialogue_coverage 兼作解析回归门禁——基准小说 A 全部分段都应被覆盖；
# 若分段解析漂移（偏移错位/丢段），该值会先跌破 1.0。
# 此前脚本只 print 且恒 return 0，指标退化不会让任何环节变红。
METRIC_FLOORS: dict[str, float] = {
    "speaker_accuracy": 0.95,
    "character_resolution_accuracy": 0.95,
    "dialogue_coverage": 1.0,
    "scene_accuracy": 0.80,
}

METRIC_CEILINGS: dict[str, float] = {
    "unknown_speaker_rate": 0.10,
    "unknown_character_rate": 0.10,
    "validation_failure_rate": 0.10,
}


def _evaluate_gates(metrics: dict) -> list[str]:
    """返回未达标说明列表（空列表 = 全部通过）。"""
    failures: list[str] = []
    for key, floor in METRIC_FLOORS.items():
        value = float(metrics.get(key, 0.0))
        if value < floor:
            failures.append(f"{key} = {value:.3f} < 下限 {floor:.3f}")
    for key, ceiling in METRIC_CEILINGS.items():
        value = float(metrics.get(key, 0.0))
        if value > ceiling:
            failures.append(f"{key} = {value:.3f} > 上限 {ceiling:.3f}")
    return failures


def _parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="xMOD-AAE V2 分析评估")
    ap.add_argument("--book", default="test-novel-a",
                    help="书籍路径，或 test-novel-a（默认）")
    ap.add_argument("--limit-chapters", type=int, default=0,
                    help="仅分析前 N 章（冒烟测试）")
    ap.add_argument("--llm-mode", default="", choices=["", "cloud", "ollama"])
    ap.add_argument("--llm-endpoint", default="")
    ap.add_argument("--llm-api-key", default="")
    ap.add_argument("--llm-model", default="")
    ap.add_argument("--chunk-target", type=int, default=0)
    ap.add_argument("--chunk-min", type=int, default=0)
    ap.add_argument("--chunk-max", type=int, default=0)
    ap.add_argument("--overlap", type=int, default=0)
    ap.add_argument("--budget", type=int, default=0)
    ap.add_argument("--db", default="", help="评估用 SQLite 路径（默认临时库）")
    ap.add_argument("--speaker-accuracy-min", type=float,
                    default=METRIC_FLOORS["speaker_accuracy"])
    ap.add_argument("--dialogue-coverage-min", type=float,
                    default=METRIC_FLOORS["dialogue_coverage"])
    ap.add_argument("--no-gate", action="store_true",
                    help="只输出指标、不做门禁判定（调试用；恒返回 0）")
    # P6-03 消融：逐项关掉高级知识抽取（默认全开）。
    ap.add_argument("--no-facts", action="store_true", help="不抽取 facts")
    ap.add_argument("--no-events", action="store_true", help="不抽取 events")
    ap.add_argument("--no-relationships", action="store_true",
                    help="不抽取 relationship_updates")
    return ap.parse_args()


def main() -> int:
    args = _parse_args()

    from character_engine.character_store import CharacterStore
    from storage.repository import AnalysisRepository
    from services.analysis_service import AnalysisService
    from text_processor.chapter import split as split_chapters

    # ── 书籍来源 ────────────────────────────────────────────────
    ground_truth = []
    if args.book == "test-novel-a":
        from tests.fixtures.test_novel_a import (
            CHARACTERS as GT_CHARACTERS,
            FULL_TEXT,
            GROUND_TRUTH,
            CHAPTERS as GT_CHAPTERS,
        )

        text = FULL_TEXT
        title = "测试小说A"
        ground_truth = list(GROUND_TRUTH)
    else:
        from text_processor.encoding import load

        text = load(args.book)
        title = os.path.basename(args.book)

    if args.limit_chapters:
        parts = split_chapters(text)
        text = "\n\n".join(content for _t, content in parts[: args.limit_chapters])
        limit_titles = {t for t, _c in parts[: args.limit_chapters]}
        ground_truth = [
            g for g in ground_truth
            if g.chapter in limit_titles
        ]

    # ── 存储与配置 ──────────────────────────────────────────────
    db_path = args.db or os.path.join(
        tempfile.gettempdir(), f"xmod_eval_{uuid.uuid4().hex[:8]}.db"
    )
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)

    book_id = str(uuid.uuid4())
    book_file = os.path.join(tempfile.gettempdir(), f"xmod_eval_{book_id[:8]}.txt")
    with open(book_file, "w", encoding="utf-8") as fh:
        fh.write(text)
    store.add_book(book_id, title, book_file)

    settings: dict[str, str] = {
        "llm_mode": args.llm_mode or os.environ.get("XMOD_LLM_MODE", "cloud"),
        "llm_endpoint": args.llm_endpoint or os.environ.get("XMOD_LLM_ENDPOINT", ""),
        "llm_api_key": args.llm_api_key or os.environ.get("XMOD_LLM_API_KEY", ""),
        "llm_model": args.llm_model or os.environ.get("XMOD_LLM_MODEL", "deepseek-chat"),
    }
    for key, value in (
        ("chunk_target_size", args.chunk_target),
        ("chunk_min_size", args.chunk_min),
        ("chunk_max_size", args.chunk_max),
        ("overlap_size", args.overlap),
        ("budget_tokens", args.budget),
    ):
        if value:
            settings[key] = str(value)

    for flag, key in (
        (args.no_facts, "extract_facts"),
        (args.no_events, "extract_events"),
        (args.no_relationships, "extract_relationships"),
    ):
        if flag:
            settings[key] = "off"

    if settings["llm_mode"] == "cloud" and (
        not settings["llm_endpoint"] or not settings["llm_api_key"]
    ):
        print("error = cloud 模式需要 --llm-endpoint 与 --llm-api-key"
              "（或 XMOD_LLM_ENDPOINT / XMOD_LLM_API_KEY 环境变量）")
        return 2

    # ── 分析 ────────────────────────────────────────────────────
    service = AnalysisService.build(store, repo, settings)

    def progress(cur: int, total: int, msg: str):
        sys.stderr.write(f"\r[{cur}/{total}] {msg}")
        sys.stderr.flush()

    start = time.time()
    profiles, _segments = service.analyze_book(book_id, progress_cb=progress)
    elapsed = time.time() - start
    sys.stderr.write("\n")

    chunks = repo.get_done_chunks(book_id)
    print(f"book = {title}")
    print(f"chapters = {len(repo.get_chapters(book_id))}")
    print(f"chunks_done = {len(chunks)}")
    print(f"characters = {len(profiles)}")
    print(f"elapsed_sec = {elapsed:.1f}")

    # ── §30 指标（仅测试小说 A 有 ground truth）─────────────────
    if not ground_truth:
        print("metrics = n/a (无 ground truth)")
        return 0

    from tests.metrics import compute_metrics

    gt_by_text = {g.text: g for g in ground_truth}
    # 三元键匹配（chapter, para_index, span_index）与 metrics 一致：按文本
    # 去重会把重复台词误判成同一条，覆盖率与准确率都会被高估。
    gt_by_key = {
        (g.chapter, g.para_index, g.span_index): g for g in ground_truth
    }
    chapter_title_by_index = {
        c["chapter_index"]: c["title"] for c in repo.get_chapters(book_id)
    }
    char_name_by_id = {c["id"]: c["name"] for c in repo.list_characters(book_id)}
    scene_by_id = {s["id"]: s for s in repo.get_scenes(book_id)}

    predictions = []
    for seg in repo.get_dialogue_segments(book_id):
        chapter_title = chapter_title_by_index.get(seg["chapter_index"], "")
        gt = gt_by_key.get((chapter_title, seg["para_index"], seg["span_index"]))
        if gt is None:
            continue
        scene_row = scene_by_id.get(seg["scene_id"])
        predictions.append(
            {
                "chapter": chapter_title,
                "para_index": seg["para_index"],
                "span_index": seg["span_index"],
                "text": seg["text"],
                "speaker": char_name_by_id.get(seg["speaker_id"]),
                "character_id": char_name_by_id.get(seg["speaker_id"]),
                "scene": (scene_row["location"] or None) if scene_row else None,
                "confidence": 0.0,
                "validation_passed": True,
            }
        )

    # character_id 用规范名对齐（GT char_xxx 为展示概念）
    metrics_gt = [
        type("GT", (), {
            "chapter": g.chapter,
            "para_index": g.para_index,
            "span_index": g.span_index,
            "text": g.text,
            "speaker": g.speaker,
            "character_id": GT_CHARACTERS[g.character_id],
            "scene": g.scene,
        })()
        for g in ground_truth
    ]
    metrics = compute_metrics(predictions, metrics_gt)
    for key in (
        "speaker_accuracy",
        "character_resolution_accuracy",
        "dialogue_coverage",
        "unknown_speaker_rate",
        "unknown_character_rate",
        "scene_accuracy",
        "validation_failure_rate",
    ):
        print(f"{key} = {metrics[key]:.3f}")
    print(f"matched_dialogues = {int(metrics['matched_dialogues'])}")
    print(f"total_ground_truth = {int(metrics['total_ground_truth'])}")

    # ── 门禁与退出码 ────────────────────────────────────────────
    METRIC_FLOORS["speaker_accuracy"] = args.speaker_accuracy_min
    METRIC_FLOORS["dialogue_coverage"] = args.dialogue_coverage_min

    failures = _evaluate_gates(metrics)
    if args.no_gate:
        print(f"gate = skipped ({len(failures)} 项未达标)")
        return 0
    if failures:
        for item in failures:
            print(f"gate_fail = {item}")
        print("gate = failed")
        return 1
    print("gate = passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
