# -*- coding: utf-8 -*-
"""章节端点：章节列表 + 章节视图（reader_service 黄金契约）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path

from ..auth import require_token
from ..deps import get_deps
from ..reader_service import ReaderService

router = APIRouter(prefix="/api/books", tags=["chapters"])


def _service() -> ReaderService:
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return ReaderService(deps)


@router.get(
    "/{book_id}/chapters",
    dependencies=[Depends(require_token)],
)
async def chapter_list(book_id: str):
    service = _service()
    try:
        data = service.open_book(book_id)
    except (FileNotFoundError, IndexError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "bookId": book_id,
        "totalChapters": data.total_chapters,
        "chapterIndex": data.position[0],
        "chapters": [
            {"index": i, "title": title}
            for i, title in enumerate(c["title"] for c in data.chapters)
        ],
    }


@router.get(
    "/{book_id}/chapters/{chapter_index}",
    dependencies=[Depends(require_token)],
)
async def chapter_view(
    book_id: str,
    chapter_index: int = Path(ge=0),
):
    try:
        return _service().build_chapter_view(book_id, chapter_index)
    except (FileNotFoundError, IndexError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
