# -*- coding: utf-8 -*-
"""刷新章节黄金 JSON：只允许新增字段（P4-05 的 speakerSource）。

规则：先用「去掉新增字段」的新视图与旧黄金逐字段比较；完全一致才写回，
否则中止并打印差异。禁止用重录黄金掩盖内容/坐标变化。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _REPO)
sys.path.insert(0, os.path.join(_REPO, "src"))


def strip_new(payload):
    """递归去掉本次新增的 speakerSource，得到可与旧黄金比较的投影。"""
    if isinstance(payload, dict):
        return {k: strip_new(v) for k, v in payload.items() if k != 'speakerSource'}
    if isinstance(payload, list):
        return [strip_new(item) for item in payload]
    return payload


def main() -> None:
    os.environ.setdefault("XMOD_AAE_DATA_DIR", tempfile.mkdtemp(prefix="p4-golden-data-"))
    from fastapi.testclient import TestClient

    from src.server.analysis_jobs import reset_manager
    from src.server.app import create_app
    from src.server.config import ServerConfig
    from src.server.deps import get_deps, reset_deps
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    golden_path = os.path.join(_REPO, 'tests', 'fixtures', 'golden', 'chapter_views.json')
    with open(golden_path, encoding='utf-8') as handle:
        old = json.load(handle)

    tmp = tempfile.mkdtemp(prefix='p4-golden-store-')
    ctx = seed_analyzed_store(os.path.join(tmp, 'store.db'), tmp)
    reset_deps()
    reset_manager()
    app = create_app(
        ServerConfig(port=0, token=""),
        db_path=ctx["db_path"],
        cache_dir=os.path.join(tmp, "cache"),
    )
    fresh = {}
    with TestClient(app) as client:
        get_deps().playback._start_preload = lambda s, i: None
        for key in old:
            index = int(key.split('_')[1])
            response = client.get(f'/api/books/{BOOK_ID}/chapters/{index}')
            if response.status_code != 200:
                raise SystemExit(f'{key}: HTTP {response.status_code} {response.text[:200]}')
            fresh[key] = response.json()
    ctx['repo'].close()
    ctx['store'].close()
    reset_deps()
    reset_manager()

    for key, old_view in old.items():
        if strip_new(fresh[key]) != old_view:
            raise SystemExit(f'{key}: 除 speakerSource 外黄金内容有变化，拒绝重录')

    counts = {'ai': 0, 'manual': 0, 'none': 0}
    for view in fresh.values():
        for paragraph in view['paragraphs']:
            for segment in paragraph['segments']:
                source = segment.get('speakerSource')
                counts['none' if source is None else source] = (
                    counts['none' if source is None else source].get(source, 0) + 1
                    if False else counts.get(source, 0) + 1
                )
    with open(golden_path, 'w', encoding='utf-8', newline='\n') as handle:
        json.dump(fresh, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(f'golden refreshed: {len(fresh)} chapters; speakerSource counts={counts}')


if __name__ == '__main__':
    main()
