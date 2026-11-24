# -*- coding: utf-8 -*-
"""章节端点：章节列表 + 章节视图。

DTO 由 ``BookService``/``ReaderService`` 产出（含读侧修订 revisionId/revisionKind），
路由只负责错误映射。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path

from services.book_service import BookNotFoundError

from ..auth import require_token
from ..contracts import ChapterListResponse, ChapterView
from ..deps import get_book_service

router = APIRouter(prefix="/api/books", tags=["chapters"])

_NOT_FOUND = (FileNotFoundError, IndexError, BookNotFoundError)


@router.get(
    "/{book_id}/chapters",
    dependencies=[Depends(require_token)],
    response_model=ChapterListResponse,
)
async def chapter_list(book_id: str):
    try:
        return get_book_service().chapter_list(book_id)
    except _NOT_FOUND as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/{book_id}/chapters/{chapter_index}",
    dependencies=[Depends(require_token)],
    response_model=ChapterView,
)
async def chapter_view(
    book_id: str,
    chapter_index: int = Path(ge=0),
):
    try:
        return get_book_service().chapter_view(book_id, chapter_index)
    except _NOT_FOUND as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
