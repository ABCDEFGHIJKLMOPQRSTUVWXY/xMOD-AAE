# -*- coding: utf-8 -*-
"""播放控制 / ack / 音频端点（单会话，SSE 事件见 server/playback.py）。

- 控制动作走 POST JSON；客户端 ack（chunk_started/chunk_ended/audio_error）
  驱动服务端推进；
- ``/api/audio/.../chunks/{index}`` 就绪返回音频文件；未就绪 404
  ``{"pending": true}``（客户端据此进入等待态）。
"""
from __future__ import annotations

import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from ..auth import require_token
from ..contracts import (
    AckResult,
    AudioPreviewBody,
    AudioPreviewResult,
    ContractError,
    ErrorCode,
    OkResponse,
    PlaybackAckBody,
    PlaybackLoadBody,
    PlaybackPlayBody,
    PlaybackSeekBody,
    PlaybackSnapshot,
    PlaybackSpeedBody,
    PlaybackVolumeBody,
    TakeoverBody,
)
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


CLIENT_HEADER = "X-Client-Id"
_CONFLICT_MESSAGE = "另一标签页正在控制播放，请先接管（POST /api/playback/takeover）"


def _session():
    session = get_deps().playback
    if session is None:
        raise HTTPException(status_code=503, detail="播放服务未初始化")
    return session


def _client_id(request: Request) -> str:
    """标签页标识：前端每个请求带 X-Client-Id；缺省 = 过渡期旧客户端。"""
    return (request.headers.get(CLIENT_HEADER) or "").strip()


def _claim(session, client_id: str):
    """推进正文的控制必须先确认自己是活动客户端（首个客户端自动认领）。"""
    if not session.claim_client(client_id):
        raise ContractError(
            ErrorCode.conflict, _CONFLICT_MESSAGE, entity_id="playback"
        )


def _ticket(body: PlaybackAckBody) -> dict | None:
    """ACK 票据：三个标识都没带 = 过渡期旧客户端（None）；否则严格匹配。"""
    if (
        body.sessionId is None
        and body.generation is None
        and body.playRequestId is None
    ):
        return None
    return {
        "sessionId": body.sessionId or "",
        "generation": body.generation if body.generation is not None else -1,
        "playRequestId": body.playRequestId or "",
        "audioChunkId": body.audioChunkId or "",
    }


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
    # P3-09：恢复「已确认起播位置」（同章才复用存下来的 chunk 序号）
    store = get_deps().store
    start_index = 0
    if store is not None:
        stored_chapter, stored_chunk = store.get_position(book_id)
        if stored_chapter == chapter_index:
            start_index = int(stored_chunk or 0)
    session.load_chapter(
        book_id,
        chapter_index,
        view["title"],
        chunks_from_view(view),
        speed=session.speed,
        start_index=start_index,
        total_chapters=int(view.get("totalChapters") or 0),
    )
    return session.snapshot().to_dict()


# ── 控制 ─────────────────────────────────────────────────────────
@router.post(
    "/playback/load",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def load_chapter(request: Request, body: PlaybackLoadBody):
    session = _session()
    _claim(session, _client_id(request))
    return _load_if_needed(body.bookId, body.chapterIndex)


@router.post(
    "/playback/play",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def play(request: Request, body: PlaybackPlayBody):
    session = _session()
    _claim(session, _client_id(request))
    if body.bookId is not None:
        chapter_index = body.chapterIndex if body.chapterIndex is not None else (
            session.chapter_index
        )
        _load_if_needed(body.bookId, chapter_index)
    if not session.chunks:
        raise HTTPException(status_code=409, detail="未加载章节")
    session.play()
    return session.snapshot().to_dict()


@router.post(
    "/playback/pause",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def pause():
    _session().pause()
    return _session().snapshot().to_dict()


@router.post(
    "/playback/stop",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def stop():
    _session().stop()
    return _session().snapshot().to_dict()


@router.post(
    "/playback/next",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def next_chunk(request: Request):
    session = _session()
    _claim(session, _client_id(request))
    session.next_chunk()
    return session.snapshot().to_dict()


@router.post(
    "/playback/prev",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def prev_chunk(request: Request):
    session = _session()
    _claim(session, _client_id(request))
    session.prev_chunk()
    return session.snapshot().to_dict()


@router.post(
    "/playback/seek",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def seek(request: Request, body: PlaybackSeekBody):
    session = _session()
    _claim(session, _client_id(request))
    snapshot = session.snapshot()
    if not snapshot.loaded or not snapshot.total_chunks:
        # 会话没装载章节（服务端刚重启/分析后未重载/前端快照过期）：这不是参数
        # 越界，回 409 让前端重新 load，而不是把 400 越界丢给用户。
        raise HTTPException(status_code=409, detail="未加载章节，请先加载章节再定位")
    if not session.seek_to_chunk(body.index):
        raise HTTPException(
            status_code=400,
            detail=(
                f"chunk 越界：index={body.index}，"
                f"本章共 {snapshot.total_chunks} 句（0-{snapshot.total_chunks - 1}）"
            ),
        )
    return session.snapshot().to_dict()


@router.post(
    "/playback/speed",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def speed(body: PlaybackSpeedBody):
    session = _session()
    session.set_speed(body.speed)
    return session.snapshot().to_dict()


@router.post(
    "/playback/volume",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def volume(body: PlaybackVolumeBody):
    session = _session()
    session.set_volume(body.volume)
    return session.snapshot().to_dict()


# ── 客户端 ack ───────────────────────────────────────────────────
@router.post(
    "/playback/ack/chunk-started",
    dependencies=[Depends(require_token)],
    response_model=AckResult,
)
async def ack_chunk_started(request: Request, body: PlaybackAckBody):
    session = _session()
    if not session.client_allowed(_client_id(request)):
        raise ContractError(ErrorCode.conflict, _CONFLICT_MESSAGE, entity_id="playback")
    return {"ok": True, **session.apply_ack("started", body.index, _ticket(body))}


@router.post(
    "/playback/ack/chunk-ended",
    dependencies=[Depends(require_token)],
    response_model=AckResult,
)
async def ack_chunk_ended(request: Request, body: PlaybackAckBody):
    session = _session()
    if not session.client_allowed(_client_id(request)):
        raise ContractError(ErrorCode.conflict, _CONFLICT_MESSAGE, entity_id="playback")
    return {"ok": True, **session.apply_ack("ended", body.index, _ticket(body))}


@router.post(
    "/playback/ack/audio-error",
    dependencies=[Depends(require_token)],
    response_model=AckResult,
)
async def ack_audio_error(request: Request, body: PlaybackAckBody):
    session = _session()
    if not session.client_allowed(_client_id(request)):
        raise ContractError(ErrorCode.conflict, _CONFLICT_MESSAGE, entity_id="playback")
    return {
        "ok": True,
        **session.apply_ack("audio_error", body.index, _ticket(body), body.message),
    }


@router.post(
    "/playback/takeover",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def takeover(body: TakeoverBody):
    """显式接管：旧标签页的代次立即失效，后续 ACK 全部被丢弃。"""
    session = _session()
    client_id = (body.clientId or "").strip()
    if not client_id:
        raise ContractError(
            ErrorCode.invalid_request, "clientId 不能为空", entity_id="playback"
        )
    session.claim_client(client_id, takeover=True)
    # 新活动客户端要广播出去：旧标签页收到后停止本地音频并切到观察态，
    # 否则两个标签页会同时出声（P4-07 完成条件「两个标签页不重复出声」）。
    session.broadcast_state()
    return session.snapshot().to_dict()


# ── 试听（P3-09）：独立于正文队列，不改阅读进度 ──────────────────
@router.post(
    "/audio/preview",
    dependencies=[Depends(require_token)],
    response_model=AudioPreviewResult,
)
async def preview_audio(body: AudioPreviewBody):
    """音色试听：复用驱动与缓存，但不进入正文队列、不改阅读进度。

    策略：**不暂停正文、不认领播放控制权**；同一句话命中缓存时与正文共用同一文件
    （CacheManager 的 ``mark_in_use`` 会保护它不被淘汰）。失败只回试听错误，不写
    会话的 ``error``，因此不会被误报成正文播放失败。
    """
    deps = get_deps()
    cache = deps.cache_manager
    if cache is None or deps.driver_manager is None:
        raise HTTPException(status_code=503, detail="试听依赖未初始化")
    driver = deps.driver_manager.get_driver(body.driver)
    if driver is None:
        raise ContractError(
            ErrorCode.invalid_request, f"未知 TTS 驱动: {body.driver}", entity_id="preview"
        )
    # 驱动是同步实现（edge-tts 在内部 asyncio.run）：必须在工作线程里跑，
    # 直接在事件循环线程调用会让合成协程永远得不到 await（502）。
    from fastapi.concurrency import run_in_threadpool

    result = await run_in_threadpool(
        lambda: cache.get_or_synthesize_result(
            body.text,
            body.voiceId,
            1.0,
            driver.synthesize,
            driver_id=driver.id,
            voice_params=body.voiceParams,
        )
    )
    if not result.ok:
        raise ContractError(
            ErrorCode.provider_unavailable,
            f"试听合成失败：{result.error}",
            entity_id="preview",
        )
    return {
        "chunkId": result.cache_key,
        "url": f"/api/audio/cache/{result.cache_key}",
        "format": result.format,
        "durationMs": round(result.duration_ms, 1),
        "cached": result.cached,
    }


@router.get("/audio/cache/{chunk_id}", dependencies=[Depends(require_token)])
async def preview_audio_file(chunk_id: str):
    """按缓存键取试听音频（只接受 32 位十六进制键，杜绝路径穿越）。"""
    if not re.fullmatch(r"[0-9a-f]{32}", chunk_id):
        raise HTTPException(status_code=404, detail="音频不存在")
    cache = get_deps().cache_manager
    if cache is None:
        raise HTTPException(status_code=503, detail="缓存未初始化")
    for ext in ("mp3", "wav"):
        path = os.path.join(cache.cache_dir, f"{chunk_id}.{ext}")
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            media_type = _media_types.get(f".{ext}", "audio/mpeg")
            return FileResponse(path, media_type=media_type)
    return JSONResponse({"pending": True}, status_code=404)


# ── 快照 / 音频 ──────────────────────────────────────────────────
@router.get(
    "/playback/state",
    dependencies=[Depends(require_token)],
    response_model=PlaybackSnapshot,
)
async def state():
    return _session().snapshot().to_dict()


# 二进制端点：就绪回音频文件、未就绪回 404 {"pending":true}，不使用响应模型
# （契约里由 fixtures 描述，见 tests/test_contracts.py 的豁免清单）。
@router.get(
    "/audio/books/{book_id}/chapters/{chapter_index}/chunks/{index}",
    dependencies=[Depends(require_token)],
)
async def audio_file(
    book_id: str, chapter_index: int, index: int, playRequestId: str | None = None
):
    session = _session()
    try:
        path = session.audio_path(
            index, book_id=book_id, chapter_index=chapter_index, play_request_id=playRequestId
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if path is None or not os.path.exists(path):
        return JSONResponse({"pending": True}, status_code=404)
    media_type = _media_types.get(os.path.splitext(path)[1].lower(), "audio/mpeg")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})
