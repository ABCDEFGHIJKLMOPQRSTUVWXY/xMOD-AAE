# -*- coding: utf-8 -*-
"""P2-03：章节视图从规范修订按章读取。

硬约束：
- 有规范修订的书，章节请求**不打开原 TXT**；
- 不扫全书 segments，只查本章；
- 视图与 legacy 黄金数据一致（不能因为换读取路径而改口径）；
- 修订缺文本时明确失败，不偷偷回退到原文件。
"""
from __future__ import annotations

import json
import os
from unittest import mock

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GOLDEN_PATH = os.path.join(REPO_ROOT, "tests", "fixtures", "golden", "chapter_views.json")


def _golden() -> dict:
    with open(GOLDEN_PATH, encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture()
def seeded(tmp_path):
    from server.deps import init_deps
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    db_path = str(tmp_path / "store.db")
    ctx = seed_analyzed_store(db_path, str(tmp_path))
    deps = init_deps(
        db_path=db_path,
        cache_dir=str(tmp_path / "cache"),
        store=ctx["store"],
    )
    ctx["deps"] = deps
    yield ctx
    deps.analysis_repo and deps.analysis_repo.close()
    ctx["repo"].close()
    ctx["store"].close()


def _sync_canonical(ctx) -> dict:
    from tests.fixtures.test_novel_a import FULL_TEXT
    from text_processor import canonical

    return ctx["repo"].sync_canonical_revision(
        ctx["book_id"], canonical.parse(FULL_TEXT)
    )


def _forbid_txt():
    return mock.patch(
        "text_processor.encoding.load",
        side_effect=AssertionError("规范修订路径不应打开原 TXT"),
    )


def _forbid_full_scan():
    from storage.repository import AnalysisRepository

    return mock.patch.object(
        AnalysisRepository,
        "get_segments",
        side_effect=AssertionError("不应扫描全书 segments"),
    )


@pytest.mark.parametrize("chapter_index", [0, 1, 99])
def test_canonical_view_matches_golden_without_opening_txt(seeded, chapter_index):
    from server.reader_service import ReaderService

    ctx = seeded
    result = _sync_canonical(ctx)
    assert result["structure_written"] is True

    with _forbid_txt(), _forbid_full_scan():
        view = ReaderService(ctx["deps"]).build_chapter_view(
            ctx["book_id"], chapter_index
        )

    # 段落/坐标/音色必须与 legacy 黄金逐字段一致；只有读侧修订不同（这正是 P3-03 要可见的）
    assert view["revisionKind"] == "canonical"
    assert view["revisionId"].startswith("canonical:")
    assert {
        key: value for key, value in view.items() if key not in ("revisionId", "revisionKind")
    } == {
        key: value
        for key, value in _golden()[f"chapter_{chapter_index}"].items()
        if key not in ("revisionId", "revisionKind")
    }


def test_canonical_view_carries_manual_source(seeded):
    """人工指定的来源必须读侧可见（P4-05）：不是靠猜 speaker 是否为 null。"""
    from server.reader_service import ReaderService

    ctx = seeded
    segment = next(
        row
        for row in ctx["repo"].get_dialogue_segments(ctx["book_id"])
        if row.get("speaker_id")
    )
    ctx["repo"].update_segment_attribution(
        segment["id"], segment["speaker_id"], source="manual"
    )
    _sync_canonical(ctx)
    with _forbid_txt(), _forbid_full_scan():
        view = ReaderService(ctx["deps"]).build_chapter_view(
            ctx["book_id"], segment["chapter_index"]
        )
    dialogue = [
        item
        for paragraph in view["paragraphs"]
        if paragraph["paraIndex"] == segment["para_index"]
        for item in paragraph["segments"]
        if item["kind"] == "dialogue"
    ]
    assert dialogue[segment["span_index"]]["speakerSource"] == "manual"


def test_chapter_titles_come_from_revision(seeded):
    from server.reader_service import ReaderService

    ctx = seeded
    _sync_canonical(ctx)
    with _forbid_txt(), _forbid_full_scan():
        titles = ReaderService(ctx["deps"]).chapter_titles(ctx["book_id"])
    assert titles == [chapter["title"] for chapter in ctx["chapters"]]
    assert len(titles) > 3


def test_short_paragraph_visible_on_read_path(tmp_path):
    from character_engine.character_store import CharacterStore
    from server.deps import init_deps
    from server.reader_service import ReaderService
    from storage.repository import AnalysisRepository
    from text_processor import canonical

    text = "第一章 短\n\n嗯。\n\n“走吧。”老人说。\n"
    db_path = str(tmp_path / "short.db")
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    path = tmp_path / "short.txt"
    path.write_text(text, encoding="utf-8")
    store.add_book("short-book", "短段书", str(path))
    repo.sync_book_structure("short-book", [])
    repo.sync_canonical_revision("short-book", canonical.parse(text))
    deps = init_deps(db_path=db_path, cache_dir=str(tmp_path / "cache"), store=store)
    try:
        with _forbid_txt():
            view = ReaderService(deps).build_chapter_view("short-book", 0)
        texts = [paragraph["text"] for paragraph in view["paragraphs"]]
        assert "嗯。" in texts, "短段必须在阅读路径可见（legacy 解析会丢掉它）"
        assert texts[0] == "第一章 短"
    finally:
        deps.analysis_repo and deps.analysis_repo.close()
        repo.close()
        store.close()


def test_missing_revision_text_fails_fast(seeded):
    from server.reader_service import ReaderService

    ctx = seeded
    result = _sync_canonical(ctx)
    ctx["repo"]._rows(
        "DELETE FROM revision_text WHERE revision_id = ?", (result["revision_id"],)
    )
    with _forbid_txt():
        with pytest.raises(FileNotFoundError, match="规范修订缺少文本"):
            ReaderService(ctx["deps"]).build_chapter_view(ctx["book_id"], 0)


def test_view_reads_only_the_requested_chapter(seeded):
    from server.reader_service import ReaderService
    from storage.repository import AnalysisRepository

    ctx = seeded
    _sync_canonical(ctx)
    original = AnalysisRepository.get_revision_chapter
    seen: list[int] = []

    def spy(self, revision_id, chapter_index):
        seen.append(chapter_index)
        return original(self, revision_id, chapter_index)

    with mock.patch.object(AnalysisRepository, "get_revision_chapter", spy):
        ReaderService(ctx["deps"]).build_chapter_view(ctx["book_id"], 2)
    assert seen == [2]

def test_revision_text_is_read_once_per_revision(seeded):
    """单章视图不重复读整本规范文本（P4 性能）：同一修订第二次命中进程内缓存。

    没有缓存时每次章节查询都要把整本规范文本读进内存（11.1M 字小说实测 66 ms，
    占单章视图 81 ms 的八成）。缓存按 (库, 修订) 键存，修订内容不可变。
    """
    from server.reader_service import ReaderService, clear_revision_text_cache
    from storage.repository import AnalysisRepository

    ctx = seeded
    _sync_canonical(ctx)
    clear_revision_text_cache()
    original = AnalysisRepository.get_revision_text
    calls: list[str] = []

    def spy(self, revision_id):
        calls.append(revision_id)
        return original(self, revision_id)

    try:
        with mock.patch.object(AnalysisRepository, "get_revision_text", spy):
            first = ReaderService(ctx['deps']).build_chapter_view(ctx['book_id'], 0)
            second = ReaderService(ctx['deps']).build_chapter_view(ctx['book_id'], 1)
    finally:
        clear_revision_text_cache()
    assert len(calls) == 1, "同一修订只应查库一次"
    assert first["paragraphs"] and second["paragraphs"]
