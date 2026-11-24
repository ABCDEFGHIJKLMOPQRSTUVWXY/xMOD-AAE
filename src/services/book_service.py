# -*- coding: utf-8 -*-
"""书籍/章节/阅读位置的应用服务（P3-03）。

路由不再组织存储逻辑：列表/详情/导入/进度/删除都从这里走，DTO 也在这里收敛。
读侧（章节结构、富化说话人、切句）仍由 :class:`server.reader_service.ReaderService`
负责——它是 Qt 与 Web 共用的同一份实现（P2-03 起按修订读，不重解析全书）。
"""
from __future__ import annotations

import logging
import os
import uuid
from typing import Any, Callable

logger = logging.getLogger(__name__)


class BookNotFoundError(LookupError):
    """书不存在（路由映射 404）。"""


class BookConflictError(RuntimeError):
    """有任务在跑/重复导入等冲突（路由映射 409）。"""


class BookImportError(ValueError):
    """导入请求本身不合法（路由映射 400）。"""


_ACTIVE_JOB_STATES = ("running", "cancelling")


class BookService:
    """书籍域的应用服务：唯一写入入口 + 统一 DTO。

    Args:
        store: ``CharacterStore``（books/characters/voice_map/settings）。
        reader: ``ReaderService``（章节列表与视图）。
        playback: 播放会话（删除时先停止；可为 None）。
        active_job: ``() -> dict | None``，返回当前分析任务状态（用于删除互斥）。
        books_dir: ``() -> str``，导入文件落盘目录（测试注入 tmp）。
    """

    def __init__(
        self,
        store: Any,
        reader: Any,
        playback: Any = None,
        active_job: Callable[[], dict | None] | None = None,
        books_dir: Callable[[], str] | None = None,
    ) -> None:
        self._store = store
        self._reader = reader
        self._playback = playback
        self._active_job = active_job
        self._books_dir = books_dir

    # ── 读 ────────────────────────────────────────────────────────
    def list_books(self) -> list[dict]:
        repo = self._open_repo()
        try:
            return [self._dto(row, repo) for row in self._store.get_books()]
        finally:
            self._close_repo(repo)

    def get_book(self, book_id: str) -> dict:
        row = self._store.get_book(book_id)
        if row is None:
            raise BookNotFoundError(f"书籍不存在: {book_id}")
        repo = self._open_repo()
        try:
            return self._dto(row, repo)
        finally:
            self._close_repo(repo)

    def chapter_list(self, book_id: str) -> dict:
        return self._reader.build_chapter_list(book_id)

    def chapter_view(self, book_id: str, chapter_index: int) -> dict:
        return self._reader.build_chapter_view(book_id, chapter_index)

    # ── 写 ────────────────────────────────────────────────────────
    def save_position(self, book_id: str, chapter_index: int, chunk_index: int) -> dict:
        """统一进度保存：先确认书存在，再落库（越界由调用方/播放侧保证）。"""
        if self._store.get_book(book_id) is None:
            raise BookNotFoundError(f"书籍不存在: {book_id}")
        self._store.update_position(book_id, int(chapter_index), int(chunk_index))
        return {"ok": True}

    def import_txt(self, filename: str | None, raw: bytes) -> dict:
        """导入 TXT：校验 → 落盘 → 建行 → 返回 DTO。"""
        name = os.path.basename(filename or "book.txt")
        if not name.lower().endswith(".txt"):
            raise BookImportError("仅支持 txt 文本文件")
        if not raw:
            raise BookImportError("空文件")

        # P4-03：导入时就验证编码与有效文本，避免坏文件到第一次阅读才暴露。
        try:
            from text_processor.encoding import decode_bytes

            text = decode_bytes(raw)
        except UnicodeDecodeError as exc:
            raise BookImportError(
                "无法识别文本编码：支持 UTF-8 / GBK / UTF-16 / GB18030"
            ) from exc
        if not text.strip():
            raise BookImportError("文件内容为空")

        books_dir = (self._books_dir or _default_books_dir)()
        book_id = str(uuid.uuid4())
        title = os.path.splitext(name)[0]
        dest = os.path.join(books_dir, f"{book_id}.txt")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        try:
            with open(dest, "wb") as handle:
                handle.write(raw)
        except OSError as exc:
            raise OSError(f"无法写入书籍文件：{exc}") from exc

        try:
            added = self._store.add_book(book_id, title, dest)
        except Exception:
            self._remove_quietly(dest)
            raise
        if not added:
            # 登记失败时不能把刚写的文件留在 books/ 里当孤儿
            self._remove_quietly(dest)
            raise BookConflictError("书籍已存在")
        # P4 性能：导入即登记规范读侧修订。没有它，读侧每次章节查询都会重新
        # 打开并解析整本 TXT（实测 11.1M 字 / 21.8 MB 小说约 4.0 s 一次），
        # 登记后单章视图 ~0.08 s。失败只降级为旧修订读取，不回滚已导入的书。
        self._register_reading_revision(book_id, text)
        return self.get_book(book_id)

    def delete_book(self, book_id: str) -> dict:
        """删除书籍：分析任务在跑 → 拒绝；正在播放 → 先停；再删文件与行。"""
        row = self._store.get_book(book_id)
        if row is None:
            raise BookNotFoundError(f"书籍不存在: {book_id}")

        job = self._active_job() if self._active_job is not None else None
        if job and job.get("bookId") == book_id and job.get("state") in _ACTIVE_JOB_STATES:
            raise BookConflictError("该书正在分析，请先取消分析再删除")

        session = self._playback
        if session is not None and session.is_loaded(book_id):
            session.unload()  # 公共入口：停播、取消预载、清空装载状态

        try:
            if os.path.exists(row["filepath"]):
                os.remove(row["filepath"])
        except OSError:
            pass
        self._store.delete_book(book_id)
        return {"ok": True}

    # ── DTO ──────────────────────────────────────────────────────
    def _dto(self, row: dict, repo: Any = None) -> dict:
        position = str(row.get("position") or "0,0").split(",")
        try:
            chapter_index, chunk_index = int(position[0]), int(position[1])
        except (IndexError, ValueError):
            chapter_index, chunk_index = 0, 0

        revision_id = row.get("current_revision_id")
        revision_kind = "legacy"
        if repo is not None:
            try:
                revision = repo.get_reading_revision(row["id"])
            except Exception:  # noqa: BLE001 - 修订查询失败不该让列表 500
                revision = None
            if revision:
                revision_id = revision.get("revision_id") or revision_id
                revision_kind = revision.get("revision_kind") or revision_kind

        # P4-03：最近一次分析任务的阶段。null 表示从未分析，
        # 不能把「未分析」和「分析失败」混成同一种展示。
        analysis_state: str | None = None
        if repo is not None:
            try:
                job = repo.get_latest_job(row["id"])
            except Exception:  # noqa: BLE001 - 任务表查询失败不该让列表 500
                job = None
            if job:
                analysis_state = job.get("state")

        filepath = row["filepath"]
        return {
            "id": row["id"],
            "title": row["title"],
            "filepath": filepath,
            "chapterIndex": chapter_index,
            "chunkIndex": chunk_index,
            "createdAt": row.get("created_at"),
            "revisionId": revision_id,
            "revisionKind": revision_kind,
            "sourceMissing": not os.path.exists(filepath),
            "analysisState": analysis_state,
        }

    # ── 内部 ──────────────────────────────────────────────────────
    def _register_reading_revision(self, book_id: str, text: str) -> None:
        """登记规范读侧修订（纯读侧优化，失败不影响导入结果）。

        规范修订的文本/结构只依赖原文内容与解析器版本，重复登记是幂等的；
        这里直接用导入时已解码的 text，不再从磁盘读第二遍。
        """
        repo = self._open_repo()
        try:
            if repo is None:
                raise RuntimeError("分析库不可用")
            from text_processor import canonical

            repo.sync_canonical_revision(book_id, canonical.parse(text))
        except Exception:  # noqa: BLE001 - 读侧优化失败不能回滚用户的书
            logger.warning(
                "规范读侧修订登记失败，书籍 %s 将按旧修订读取（每次打开会重解析全文）",
                book_id,
                exc_info=True,
            )
        finally:
            self._close_repo(repo)

    def _open_repo(self):
        try:
            from storage.repository import AnalysisRepository

            return AnalysisRepository(self._store.db_path)
        except Exception:  # noqa: BLE001 - 没有分析库时 DTO 退化为 legacy
            return None

    @staticmethod
    def _remove_quietly(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _close_repo(repo: Any) -> None:
        if repo is None:
            return
        try:
            repo.close()
        except Exception:  # noqa: BLE001
            pass


def _default_books_dir() -> str:
    from config import get_books_dir

    return get_books_dir()
