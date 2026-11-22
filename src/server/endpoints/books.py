# -*- coding: utf-8 -*-
"""书籍端点：列表 / 导入（multipart）/ 详情 / 删除。"""
from __future__ import annotations

import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field

from config import get_books_dir

from ..auth import require_token
from ..deps import get_deps

router = APIRouter(prefix="/api/books", tags=["books"])


class PositionBody(BaseModel):
    chapterIndex: int = Field(ge=0)
    chunkIndex: int = Field(ge=0)


def _store():
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return deps.store


def _book_dict(row: dict) -> dict:
    """books 行 → API 形状（position 拆成 chapter/chunk）。"""
    pos = str(row.get("position") or "0,0").split(",")
    try:
        chapter, chunk = int(pos[0]), int(pos[1])
    except ValueError:
        chapter, chunk = 0, 0
    return {
        "id": row["id"],
        "title": row["title"],
        "filepath": row["filepath"],
        "chapterIndex": chapter,
        "chunkIndex": chunk,
        "createdAt": row.get("created_at"),
    }


@router.get("", dependencies=[Depends(require_token)])
async def list_books():
    return [_book_dict(b) for b in _store().get_books()]


@router.post("/import", dependencies=[Depends(require_token)])
async def import_book(file: UploadFile):
    filename = os.path.basename(file.filename or "book.txt")
    if not filename.lower().endswith(".txt"):
        raise HTTPException(status_code=400, detail="仅支持 txt 文本文件")

    book_id = str(uuid.uuid4())
    title = os.path.splitext(filename)[0]
    dest = os.path.join(get_books_dir(), f"{book_id}.txt")

    # 读入并做轻量解码校验（导入后由 encoding.load 探测实际编码）
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="空文件")
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            raw.decode("gbk")
        except UnicodeDecodeError:
            pass  # 交给读取期的编码探测兜底（UTF-16/GB18030 等）

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        with open(dest, "wb") as f:
            f.write(raw)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法写入书籍文件：{exc}") from exc

    if not _store().add_book(book_id, title, dest):
        raise HTTPException(status_code=409, detail="书籍已存在")

    row = _store().get_book(book_id)
    if row is None:
        raise HTTPException(status_code=500, detail="导入后无法读取书籍记录")
    return _book_dict(row)


@router.get("/{book_id}", dependencies=[Depends(require_token)])
async def get_book(book_id: str):
    row = _store().get_book(book_id)
    if row is None:
        raise HTTPException(status_code=404, detail="书籍不存在")
    return _book_dict(row)


@router.put("/{book_id}/position", dependencies=[Depends(require_token)])
async def update_position(book_id: str, body: PositionBody):
    """持久化阅读/播放位置（镜像 GUI：切章/停止/离开时写 position）。"""
    store = _store()
    if store.get_book(book_id) is None:
        raise HTTPException(status_code=404, detail="书籍不存在")
    store.update_position(book_id, body.chapterIndex, body.chunkIndex)
    return {"ok": True}


@router.delete("/{book_id}", dependencies=[Depends(require_token)])
async def delete_book(book_id: str):
    deps = get_deps()
    row = deps.store.get_book(book_id)
    if row is None:
        raise HTTPException(status_code=404, detail="书籍不存在")
    # 停掉该书相关会话与删除文件
    session = deps.playback
    if session is not None and session.book_id == book_id:
        with session._lock:
            session.stop_locked()
            session.book_id = ""
            session.chunks = []
    try:
        if os.path.exists(row["filepath"]):
            os.remove(row["filepath"])
    except OSError:
        pass
    deps.store.delete_book(book_id)
    return {"ok": True}
