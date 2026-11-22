# -*- coding: utf-8 -*-
"""生成章节视图黄金 JSON（章节视图/偏移/音色归属）。

用法（仓库根目录，venv python）::

    python scripts/capture_reader_golden.py

输出 ``tests/fixtures/golden/chapter_views.json``（键 ``chapter_{index}``），
供 tests/server/test_reader_service.py 快照对拍与前端 buildRuns 共用。
输出确定性：DB 状态由 tests/fixtures/reader_setup.seed_analyzed_store 构造，
不依赖用户 AppData 配置。
"""
import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))

from src.server.deps import init_deps, reset_deps  # noqa: E402
from src.server.reader_service import ReaderService  # noqa: E402

OUT_PATH = os.path.join(_REPO_ROOT, "tests", "fixtures", "golden", "chapter_views.json")


def main(argv=None):
    out = {}
    with tempfile.TemporaryDirectory() as tmpdir:
        from tests.fixtures.reader_setup import (
            GOLDEN_CHAPTER_INDEXES,
            seed_analyzed_store,
        )

        ctx = seed_analyzed_store(
            os.path.join(tmpdir, "store.db"), tmpdir
        )
        try:
            reset_deps()
            deps = init_deps(store=ctx["store"], cache_dir=tmpdir)
            service = ReaderService(deps)
            for ch_index in GOLDEN_CHAPTER_INDEXES:
                out[f"chapter_{ch_index}"] = service.build_chapter_view(
                    ctx["book_id"], ch_index
                )
        finally:
            try:
                ctx["repo"].close()
            finally:
                reset_deps()

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    keys = ", ".join(sorted(out))
    print(f"golden 已写出：{OUT_PATH}  ({keys})", file=sys.stderr)


if __name__ == "__main__":
    main()
