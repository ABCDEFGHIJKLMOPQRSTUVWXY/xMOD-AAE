# -*- coding: utf-8 -*-
"""P6-01：旧式（无规范修订）书的章节解析缓存。

测量背景：20 万字旧式书单章视图 350-394 ms，几乎全部花在每次重读文件并重新
解析全书上。缓存键是 (绝对路径, mtime, 大小)：文件一改就必须重新解析，不能把
旧正文继续吐给用户。
"""
import json
import os

import pytest

from tests.fixtures.reader_setup import BOOK_ID, BOOK_TITLE, write_novel_file


@pytest.fixture
def legacy_ctx(tmp_path, monkeypatch):
    from server.deps import init_deps, reset_deps
    from server.reader_service import ReaderService, clear_legacy_chapter_cache
    from character_engine.character_store import CharacterStore
    from storage.repository import AnalysisRepository

    directory = str(tmp_path)
    db_path = os.path.join(directory, "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    filepath = write_novel_file(directory)
    store.add_book(BOOK_ID, BOOK_TITLE, filepath)

    clear_legacy_chapter_cache()
    reset_deps()
    deps = init_deps(store=store, cache_dir=directory)
    service = ReaderService(deps)
    try:
        yield service, filepath
    finally:
        clear_legacy_chapter_cache()
        repo.close()
        store.close()
        reset_deps()


def _counting_load(monkeypatch):
    from text_processor import encoding

    calls = {"n": 0}
    original = encoding.load

    def load(path, *args, **kwargs):
        calls["n"] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(encoding, "load", load)
    return calls


def test_second_open_reuses_parsed_chapters(legacy_ctx, monkeypatch):
    service, _filepath = legacy_ctx
    calls = _counting_load(monkeypatch)

    first = service.open_book(BOOK_ID)
    assert calls["n"] == 1, "首次打开要读文件"
    second = service.open_book(BOOK_ID)
    assert calls["n"] == 1, "同一文件再次打开不应重读重解析"
    assert [c["title"] for c in first.chapters] == [c["title"] for c in second.chapters]


def test_file_change_invalidates_cache(legacy_ctx, monkeypatch):
    service, filepath = legacy_ctx
    calls = _counting_load(monkeypatch)

    before = service.open_book(BOOK_ID).total_chapters
    with open(filepath, "w", encoding="utf-8") as handle:
        handle.write("第一章 新\n\n全新的正文。\n\n第二章 也新\n\n又一段。\n")
    os.utime(filepath, (os.stat(filepath).st_atime, os.stat(filepath).st_mtime + 5))

    after = service.open_book(BOOK_ID)
    assert calls["n"] == 2, "文件变了必须重新解析"
    assert after.total_chapters != before
    assert after.chapters[0]["title"] == "第一章 新"


def test_cached_view_matches_uncached(legacy_ctx):
    from server.reader_service import clear_legacy_chapter_cache

    service, _filepath = legacy_ctx
    cached = service.build_chapter_view(BOOK_ID, 0)
    clear_legacy_chapter_cache()
    fresh = service.build_chapter_view(BOOK_ID, 0)
    assert json.dumps(cached, ensure_ascii=False, sort_keys=True) == json.dumps(
        fresh, ensure_ascii=False, sort_keys=True
    ), "缓存不能改变章节视图内容"
