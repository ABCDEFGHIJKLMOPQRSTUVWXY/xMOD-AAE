# -*- coding: utf-8 -*-
"""P3-03：书籍/章节/位置应用服务（BookService）与桌面适配一致性。

覆盖完成条件：

- 桌面过渡调用与 Web 产生一致视图 → ``test_desktop_adapter_matches_web_view``；
- 修订不匹配可见 → ``test_dto_exposes_reading_revision`` / ``test_chapter_list_exposes_revision``；
- 读取不重解析全书 → 见 ``tests/server/test_reader_service.py`` 的读侧计数用例（P2-03）；
- 删除遇到任务 → ``test_delete_refuses_when_analysis_running`` / ``test_delete_stops_playback_first``。
"""
from __future__ import annotations

import os

import pytest

from services.book_service import (
    BookConflictError,
    BookImportError,
    BookNotFoundError,
    BookService,
)
from services.reading_adapter import open_book_for_ui
from src.server.deps import init_deps, reset_deps
from src.server.reader_service import ReaderService
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store


class _PlaybackStub:
    """只实现公共入口：服务层不得读/写会话私有字段。"""

    def __init__(self, book_id: str = "") -> None:
        self.book_id = book_id
        self.chunks = [object()]
        self.unloaded = 0

    def is_loaded(self, book_id: str) -> bool:
        return bool(book_id) and self.book_id == book_id

    def unload(self) -> None:
        self.unloaded += 1
        self.book_id = ""
        self.chunks = []


@pytest.fixture
def ctx(tmp_path):
    store_ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    deps = init_deps(
        db_path=store_ctx["db_path"],
        cache_dir=str(tmp_path / "cache"),
        store=store_ctx["store"],
    )
    playback = _PlaybackStub()

    def make(active_job=None, playback_session=None) -> BookService:
        return BookService(
            store=store_ctx["store"],
            reader=ReaderService(deps),
            playback=playback_session if playback_session is not None else playback,
            active_job=active_job,
            books_dir=lambda: str(tmp_path / "books"),
        )

    yield {"store": store_ctx["store"], "deps": deps, "make": make,
           "playback": playback, "tmp": tmp_path}
    reset_deps()


# ── DTO：修订与缺文件状态 ───────────────────────────────────────────
def test_dto_exposes_reading_revision(ctx):
    service = ctx["make"]()
    books = service.list_books()
    assert books, "种子库应有书"
    book = service.get_book(BOOK_ID)
    assert book["revisionId"], "读侧修订必须可见"
    assert book["revisionKind"] in ("legacy", "canonical")
    assert book["sourceMissing"] is False
    assert set(book) == {
        "id", "title", "filepath", "chapterIndex", "chunkIndex", "createdAt",
        "revisionId", "revisionKind", "sourceMissing", "analysisState",
    }
    # 未分析 ≠ 分析失败：没有任务时必须是 null（P4-03）。
    assert book["analysisState"] is None


def test_analysis_state_reflects_latest_job(ctx):
    """书架状态取自该书最近一次分析任务；失败也不与「未分析」混淆。"""
    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(ctx["store"].db_path)
    try:
        identity = repo.ensure_book_identity(BOOK_ID)
        repo.create_job(
            "job-p4-03",
            BOOK_ID,
            identity["revision_id"],
            identity["chunk_plan_id"],
            kind="full",
        )
        repo.update_job_state("job-p4-03", "running")
    finally:
        repo.close()

    assert ctx["make"]().get_book(BOOK_ID)["analysisState"] == "running"


def test_missing_source_file_is_reported(ctx):
    service = ctx["make"]()
    book = service.get_book(BOOK_ID)
    os.remove(book["filepath"])
    assert service.get_book(BOOK_ID)["sourceMissing"] is True


def test_get_unknown_book_raises(ctx):
    with pytest.raises(BookNotFoundError):
        ctx["make"]().get_book("nope")


# ── 进度 ────────────────────────────────────────────────────────────
def test_save_position_is_unified(ctx):
    service = ctx["make"]()
    assert service.save_position(BOOK_ID, 2, 5) == {"ok": True}
    assert ctx["store"].get_position(BOOK_ID) == (2, 5)
    with pytest.raises(BookNotFoundError):
        service.save_position("nope", 0, 0)


# ── 导入 ────────────────────────────────────────────────────────────
def test_import_txt_returns_dto(ctx):
    service = ctx["make"]()
    book = service.import_txt("新书.txt", "第一章\n\n正文".encode("utf-8"))
    assert book["title"] == "新书"
    assert book["chapterIndex"] == 0 and book["chunkIndex"] == 0
    assert os.path.exists(book["filepath"])

    with pytest.raises(BookImportError):
        service.import_txt("x.pdf", b"data")
    with pytest.raises(BookImportError):
        service.import_txt("x.txt", b"")


def test_import_accepts_gbk_and_rejects_undecodable(ctx):
    """GBK 正文可导入；无法解码的二进制在写入前就报 400（不是等到阅读时 500）。"""
    service = ctx["make"]()
    gbk = service.import_txt("GBK 书.txt", "第一章 风起\n\n正文内容".encode("gbk"))
    assert gbk["title"] == "GBK 书"
    assert os.path.exists(gbk["filepath"])

    before = len(service.list_books())
    with pytest.raises(BookImportError) as excinfo:
        service.import_txt("坏文件.txt", b"\x00\xd8\x00\xd8")
    assert "编码" in str(excinfo.value)
    assert len(service.list_books()) == before, "拒绝导入时不得留下登记"

    with pytest.raises(BookImportError):
        service.import_txt("空白.txt", "  \n\n  ".encode("utf-8"))




def test_import_registers_canonical_reading_revision(ctx):
    """导入即登记规范读侧修订（P4 性能）。

    没有它，读侧每次章节查询都会重新打开并解析整本 TXT（11.1M 字 / 21.8 MB
    小说实测 ~4.0 s/章）；登记后同一本书走按章读取（~0.08 s/章）。
    """
    service = ctx["make"]()
    text = "第一章 风起\n\n正文内容。\n\n第二章 云涌\n\n再一段。"
    book = service.import_txt("新书.txt", text.encode("utf-8"))

    assert book["revisionKind"] == "canonical"
    chapter_list = service.chapter_list(book["id"])
    assert chapter_list["revisionKind"] == "canonical"
    assert chapter_list["revisionId"] == book["revisionId"]
    view = service.chapter_view(book["id"], 0)
    assert view["revisionKind"] == "canonical"


def test_import_survives_revision_registration_failure(ctx, monkeypatch):
    """读侧登记失败只降级为旧修订读取，不能把用户的书回滚掉。"""
    from storage.repository import AnalysisRepository

    def boom(self, *args, **kwargs):
        raise RuntimeError("磁盘写满")

    monkeypatch.setattr(AnalysisRepository, "sync_canonical_revision", boom)
    service = ctx["make"]()
    book = service.import_txt("降级.txt", "第一章 风起\n\n正文。".encode("utf-8"))

    assert book["revisionKind"] == "legacy"
    assert os.path.exists(book["filepath"])
    assert book["id"] in [item["id"] for item in service.list_books()]


def test_import_txt_cleans_file_when_registration_fails(ctx, monkeypatch):
    """落盘成功但登记失败：不得留下孤儿书籍文件。"""
    service = ctx["make"]()
    monkeypatch.setattr(ctx["store"], "add_book", lambda *args, **kwargs: False)
    books_dir = os.path.join(str(ctx["tmp"]), "books")

    with pytest.raises(BookConflictError):
        service.import_txt("孤儿.txt", "正文".encode("utf-8"))

    assert not os.path.isdir(books_dir) or not os.listdir(books_dir)


# ── 删除互斥 ────────────────────────────────────────────────────────
def test_delete_refuses_when_analysis_running(ctx):
    service = ctx["make"](
        active_job=lambda: {"state": "running", "bookId": BOOK_ID, "phase": "running"}
    )
    with pytest.raises(BookConflictError):
        service.delete_book(BOOK_ID)
    assert ctx["store"].get_book(BOOK_ID) is not None, "被拒绝时不得删数据"


def test_delete_ignores_jobs_of_other_books(ctx):
    service = ctx["make"](
        active_job=lambda: {"state": "running", "bookId": "other", "phase": "running"}
    )
    assert service.delete_book(BOOK_ID) == {"ok": True}


def test_delete_stops_playback_first(ctx):
    playback = _PlaybackStub(book_id=BOOK_ID)
    service = ctx["make"](playback_session=playback)
    book = service.get_book(BOOK_ID)
    service.delete_book(BOOK_ID)

    assert playback.unloaded == 1, "删除必须走 PlaybackSession.unload() 公共入口"
    assert playback.book_id == "", "卸载后不得残留已删书的 id"
    assert not os.path.exists(book["filepath"])
    assert ctx["store"].get_book(BOOK_ID) is None


# ── 章节 DTO 与桌面一致性 ───────────────────────────────────────────
def test_chapter_list_exposes_revision(ctx):
    service = ctx["make"]()
    chapter_list = service.chapter_list(BOOK_ID)
    view = service.chapter_view(BOOK_ID, 0)

    assert chapter_list["revisionId"] == view["revisionId"]
    assert chapter_list["revisionKind"] == view["revisionKind"]
    assert chapter_list["chapters"][0]["index"] == 0
    assert chapter_list["chapterIndex"] == 0


def test_desktop_adapter_matches_web_view(ctx):
    """Qt 适配器与 Web 端点走同一份 ReaderService：标题/位置/修订必须一致。"""
    deps = ctx["deps"]
    service = ctx["make"]()
    chapter_list = service.chapter_list(BOOK_ID)

    data = open_book_for_ui(
        ctx["store"], deps.driver_manager, deps.current_driver_id, BOOK_ID
    )
    assert [chunk["title"] for chunk in data.chapters] == [
        item["title"] for item in chapter_list["chapters"]
    ]
    assert data.position[0] == chapter_list["chapterIndex"]
    assert data.total_chapters == chapter_list["totalChapters"]
    assert data.revision_id == chapter_list["revisionId"]
    assert data.revision_kind == chapter_list["revisionKind"]
