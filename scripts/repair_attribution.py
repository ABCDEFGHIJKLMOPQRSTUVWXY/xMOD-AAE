# -*- coding: utf-8 -*-
"""一次性修复：用已落库的 LLM 应答重建 segments 归属（不调用 LLM）。

背景：
  库里 895 条对白中仅 341 条有 speaker_id，且分散在 34 章、无一次完整覆盖；
  processing_history 残留一条 'running'。回放证明解析器与写入路径均正常
  （ch0 应答 38 条 → 应写 30 条 → 实写 30 条），因此属于「归属写入未跑完」。
  本脚本按 storage 里现存的 analysis_results + resolve_segment 重建归属。

安全措施：
  - 先备份 store.db；
  - 以 segments 表为准，只写 speaker_id 为 NULL 且非 manual 的行；
  - segment_id 查不到时，退化为「chunk 区间内按文本唯一匹配」；
  - 默认 dry-run，加 --apply 才落盘。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src"), os.getcwd()):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from analysis_pipeline.pipeline import AnalysisPipeline  # noqa: E402
from analysis_pipeline.resolution import (  # noqa: E402
    CharacterResolver,
    ResolutionContext,
)
from character_engine.character_store import CharacterStore  # noqa: E402
from storage.repository import AnalysisRepository  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="重建对白说话人归属（离线，不调 LLM）")
    ap.add_argument("--book", default="", help="书籍 id 或标题（默认处理全部）")
    ap.add_argument("--apply", action="store_true", help="真正写库（默认仅统计）")
    ap.add_argument("--db", default="", help="覆盖 store.db 路径")
    args = ap.parse_args()

    db_path = args.db or os.path.join(os.environ["APPDATA"], "xMOD-AAE", "store.db")
    if not os.path.exists(db_path):
        print(f"error: 找不到数据库 {db_path}")
        return 2

    if args.apply:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = f"{db_path}.bak-{stamp}"
        shutil.copyfile(db_path, backup)
        print(f"已备份 → {backup}")

    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    if args.book:
        row = conn.execute(
            "SELECT id, title FROM books WHERE id = ? OR title = ?",
            (args.book, args.book),
        ).fetchone()
        books = [dict(row)] if row else []
    else:
        books = [dict(r) for r in conn.execute("SELECT id, title FROM books")]

    if not books:
        print("error: 未匹配到书籍")
        conn.close(); repo.close(); store.close()
        return 2

    grand_written = 0
    for book in books:
        book_id, title = book["id"], book["title"]
        pipeline = AnalysisPipeline(repo)
        try:
            chunks = pipeline.build_chunks(book_id)
        except Exception as exc:
            print(f"[{title}] 无法构建 chunk（跳过）: {exc}")
            continue
        chunk_range = {c.chunk_id: (c.global_start, c.global_end) for c in chunks}

        # 每个 chunk 只取最新一条结果
        latest: dict[str, dict] = {}
        for r in conn.execute(
            "SELECT chunk_id, id, status, result_json FROM analysis_results"
            " WHERE book_id = ? ORDER BY id",
            (book_id,),
        ):
            latest[r["chunk_id"]] = dict(r)

        # 段行索引
        seg_rows = repo.get_segments(book_id)
        by_id = {f"ch{row['chapter_index']}:p{row['para_index']}": [] for row in seg_rows}
        by_text: dict[str, list[dict]] = {}
        for row in seg_rows:
            by_text.setdefault(row["text"], []).append(row)
        pending = [
            r for r in seg_rows
            if r["type"] == "dialogue" and r["speaker_id"] is None
            and (r.get("speaker_source") or "") != "manual"
        ]

        resolver = CharacterResolver(repo, book_id, create_threshold=0.8)
        ctx = ResolutionContext.empty()
        written = 0
        unresolved = 0
        no_seg = 0

        for chunk_id, entry in sorted(latest.items()):
            payload = json.loads(entry["result_json"] or "{}")
            lo, hi = chunk_range.get(chunk_id, (None, None))
            new_chars = [
                type("NC", (), {
                    "name": str(n.get("name", "")),
                    "aliases": n.get("aliases") or [],
                    "role_type": str(n.get("role_type", "未知")),
                    "description": "",
                })()
                for n in payload.get("new_characters") or []
            ]
            for item in payload.get("dialogues") or []:
                seg_id = str(item.get("segment_id") or "")
                name = str(item.get("speaker_name") or "").strip()
                if not name or name in {"未知", "unknown", "none", "旁白", "narrator"}:
                    continue
                try:
                    conf = float(item.get("confidence") or 0.0)
                except (TypeError, ValueError):
                    conf = 0.0

                seg_row = repo.resolve_segment(book_id, seg_id)
                if seg_row is None:
                    # 结构漂移：在该 chunk 区间内按文本唯一匹配
                    text = str(item.get("text") or "")
                    if not text or lo is None:
                        no_seg += 1
                        continue
                    candidates = [
                        r for r in by_text.get(text, [])
                        if lo <= r["global_start"] and (
                            hi is None or r["global_end"] <= hi
                        )
                    ]
                    if len(candidates) != 1:
                        no_seg += 1
                        continue
                    seg_row = candidates[0]

                if seg_row["speaker_id"] is not None:
                    continue
                if (seg_row.get("speaker_source") or "") == "manual":
                    continue

                cid, _canonical = resolver.resolve(
                    name, new_chars, first_seen=str(chunk_id), confidence=conf,
                    context=ctx,
                )
                if cid is None:
                    unresolved += 1
                    continue
                if args.apply:
                    repo.update_segment_attribution(seg_row["id"], cid, None, "")
                written += 1

        after = repo._rows(
            """SELECT COUNT(*) AS n FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ? AND s.type='dialogue' AND s.speaker_id IS NOT NULL""",
            (book_id,),
        )[0]["n"]
        total_dlg = repo._rows(
            """SELECT COUNT(*) AS n FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ? AND s.type='dialogue'""",
            (book_id,),
        )[0]["n"]

        mode = "已写入" if args.apply else "可写入（dry-run）"
        print(
            f"[{title}] 待处理对白 {total_dlg}，其中已有归属 {after - (written if args.apply else 0)}"
            f"\n    {mode} {written} 条；解析失败 {unresolved}；段无法定位 {no_seg}"
            f"\n    结束后归属覆盖 {after if args.apply else after + written}/{total_dlg}"
        )
        grand_written += written

    conn.close()
    repo.close()
    store.close()
    print(f"\n合计{'写入' if args.apply else '可写入'} {grand_written} 条")
    if not args.apply:
        print("加 --apply 落盘（会自动备份）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
