# -*- coding: utf-8 -*-
"""播放控制 / ack / 音频端点（单会话，SSE 事件见 server/playback.py）。

- 控制动作走 POST JSON；客户端 ack（chunk_started/chunk_ended/audio_error）
  驱动服务端推进；
- ``/api/audio/.../chunks/{index}`` 就绪返回音频文件；未就绪 404
  ``{"pending": true}``（客户端据此进入等待态）。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..auth import require_token
from ..deps import get_deps
from ..playback import chunks_from_view
from ..reader_service import ReaderService

router = APIRouter(prefix="/api", tags=["playback"])

_media_types = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
}


def _session():
    session = get_deps().playback
    if session is None:
        raise HTTPException(status_code=503, detail="播放服务未初始化")
    return session


def _load_if_needed(book_id: str, chapter_index: int) -> dict:
    """让会话装载指定章节（与当前不一致才重建 chunk 列表）。"""
    session = _session()
    if (
        session.book_id == book_id
        and session.chapter_index == chapter_index
        and session.chunks
    ):
        return session.snapshot().to_dict()
    deps = get_deps()
    try:
        view = ReaderService(deps).build_chapter_view(book_id, chapter_index)
    except (FileNotFoundError, IndexError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    session.load_chapter(
        book_id,
        chapter_index,
        view["title"],
        chunks_from_view(view),
        speed=session.speed,
    )
    return session.snapshot().to_dict()


class LoadBody(BaseModel):
    bookId: str
    chapterIndex: int = Field(ge=0)


class PlayBody(BaseModel):
    bookId: str | None = None
    chapterIndex: int | None = Field(default=None, ge=0)


class SeekBody(BaseModel):
    index: int = Field(ge=0)


class SpeedBody(BaseModel):
    speed: float = Field(ge=0.25, le=3.0)


class VolumeBody(BaseModel):
    volume: float = Field(ge=0.0, le=1.0)


class AckBody(BaseModel):
    index: int = Field(ge=0)
    message: str = ""


# ── 控制 ─────────────────────────────────────────────────────────
@router.post("/playback/load", dependencies=[Depends(require_token)])
async def load_chapter(body: LoadBody):
    return _load_if_needed(body.bookId, body.chapterIndex)


@router.post("/playback/play", dependencies=[Depends(require_token)])
async def play(body: PlayBody):
    session = _session()
    if body.bookId is not None:
        chapter_index = body.chapterIndex if body.chapterIndex is not None else (
            session.chapter_index
        )
        _load_if_needed(body.bookId, chapter_index)
    if not session.chunks:
        raise HTTPException(status_code=409, detail="未加载章节")
    session.play()
    return session.snapshot().to_dict()


@router.post("/playback/pause", dependencies=[Depends(require_token)])
async def pause():
    _session().pause()
    return _session().snapshot().to_dict()


@router.post("/playback/stop", dependencies=[Depends(require_token)])
async def stop():
    _session().stop()
    return _session().snapshot().to_dict()


@router.post("/playback/next", dependencies=[Depends(require_token)])
async def next_chunk():
    _session().next_chunk()
    return _session().snapshot().to_dict()


@router.post("/playback/prev", dependencies=[Depends(require_token)])
async def prev_chunk():
    _session().prev_chunk()
    return _session().snapshot().to_dict()


@router.post("/playback/seek", dependencies=[Depends(require_token)])
async def seek(body: SeekBody):
    session = _session()
    if not session.seek_to_chunk(body.index):
        raise HTTPException(status_code=400, detail="chunk 越界")
    return session.snapshot().to_dict()


@router.post("/playback/speed", dependencies=[Depends(require_token)])
async def speed(body: SpeedBody):
    session = _session()
    session.set_speed(body.speed)
    return session.snapshot().to_dict()


@router.post("/playback/volume", dependencies=[Depends(require_token)])
async def volume(body: VolumeBody):
    session = _session()
    session.set_volume(body.volume)
    return session.snapshot().to_dict()


# ── 客户端 ack ───────────────────────────────────────────────────
@router.post("/playback/ack/chunk-started", dependencies=[Depends(require_token)])
async def ack_chunk_started(body: AckBody):
    _session().ack_chunk_started(body.index)
    return {"ok": True}


@router.post("/playback/ack/chunk-ended", dependencies=[Depends(require_token)])
async def ack_chunk_ended(body: AckBody):
    _session().ack_chunk_ended(body.index)
    return {"ok": True}


@router.post("/playback/ack/audio-error", dependencies=[Depends(require_token)])
async def ack_audio_error(body: AckBody):
    _session().ack_audio_error(body.index, body.message)
    return {"ok": True}


# ── 快照 / 音频 ──────────────────────────────────────────────────
@router.get("/playback/state", dependencies=[Depends(require_token)])
async def state():
    return _session().snapshot().to_dict()


@router.get(
    "/audio/books/{book_id}/chapters/{chapter_index}/chunks/{index}",
    dependencies=[Depends(require_token)],
)
async def audio_file(book_id: str, chapter_index: int, index: int):
    session = _session()
    if (
        session.book_id != book_id
        or session.chapter_index != chapter_index
    ):
        raise HTTPException(status_code=404, detail="会话章节不匹配")
    path = session.audio_path(index)
    if path is None or not os.path.exists(path):
        return JSONResponse({"pending": True}, status_code=404)
    media_type = _media_types.get(os.path.splitext(path)[1].lower(), "audio/mpeg")
    return FileResponse(path, media_type=media_type)
