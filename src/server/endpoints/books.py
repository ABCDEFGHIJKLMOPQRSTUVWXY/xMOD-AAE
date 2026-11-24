# -*- coding: utf-8 -*-
"""书籍端点：列表 / 导入（multipart）/ 详情 / 进度 / 删除。

P3-03 起这里只做参数校验与错误映射：读写逻辑全在 ``services.book_service``，
路由不再直接组织存储、文件与播放会话。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from services.book_service import (
    BookConflictError,
    BookImportError,
    BookNotFoundError,
)

from ..auth import require_token
from ..contracts import Book, OkResponse, PositionBody
from ..deps import get_book_service

router = APIRouter(prefix="/api/books", tags=["books"])


@router.get("", dependencies=[Depends(require_token)], response_model=list[Book])
async def list_books():
    return get_book_service().list_books()


@router.post("/import", dependencies=[Depends(require_token)], response_model=Book)
async def import_book(file: UploadFile):
    raw = await file.read()
    try:
        # 导入含解码 + 规范修订登记（实测 21.8 MB 小说 ~6.6 s），属于阻塞的
        # 文件/CPU/数据库操作：必须离开事件循环线程，否则 SSE 心跳、进度和
        # 其他请求会被整段卡住（REFACTOR_PLAN §7.1）。
        return await run_in_threadpool(
            get_book_service().import_txt, file.filename, raw
        )
    except BookImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BookConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{book_id}", dependencies=[Depends(require_token)], response_model=Book)
async def get_book(book_id: str):
    try:
        return get_book_service().get_book(book_id)
    except BookNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put(
    "/{book_id}/position",
    dependencies=[Depends(require_token)],
    response_model=OkResponse,
)
async def update_position(book_id: str, body: PositionBody):
    """持久化阅读/播放位置（切章/停止/离开时写 position）。"""
    try:
        return get_book_service().save_position(
            book_id, body.chapterIndex, body.chunkIndex
        )
    except BookNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete(
    "/{book_id}",
    dependencies=[Depends(require_token)],
    response_model=OkResponse,
)
async def delete_book(book_id: str):
    """删除书籍：分析在跑 → 409；正在播放 → 先停；然后删文件与行。"""
    try:
        return get_book_service().delete_book(book_id)
    except BookNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
