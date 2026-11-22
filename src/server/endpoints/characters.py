# -*- coding: utf-8 -*-
"""角色端点：列表、音色更新（镜像 _on_character_voice_changed：写库+停播）、
段级人工归属（镜像 _on_speaker_assign_requested：resolve/update/clear/new）。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import require_token
from ..deps import get_deps

router = APIRouter(prefix="/api", tags=["characters"])


class VoiceBody(BaseModel):
    driver: str
    voiceId: str
    voiceParams: dict | None = None


class AssignSpeakerBody(BaseModel):
    mode: Literal["character", "new", "clear"]
    characterId: int | None = None  # mode=character
    name: str | None = None  # mode=new


def _store():
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return deps.store


def _require_book(book_id: str):
    store = _store()
    if store.get_book(book_id) is None:
        raise HTTPException(status_code=404, detail="书籍不存在")
    return store


def _playback():
    return get_deps().playback


@router.get(
    "/books/{book_id}/characters",
    dependencies=[Depends(require_token)],
)
async def list_characters(book_id: str):
    _require_book(book_id)
    return _store().get_characters(book_id)


@router.put(
    "/books/{book_id}/characters/{character_id}/voice",
    dependencies=[Depends(require_token)],
)
async def update_character_voice(
    book_id: str,
    character_id: int,
    body: VoiceBody,
):
    """改角色音色：写 characters + voice_map，播放中则停播（GUI 同语义）。"""
    store = _require_book(book_id)
    row = next(
        (c for c in store.get_characters(book_id) if c.get("id") == character_id),
        None,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    speaker = row.get("canonical_name") or row.get("name")
    store.update_character_voice(
        book_id, speaker, body.voiceId, body.driver, body.voiceParams
    )

    session = _playback()
    if session is not None and session.is_playing and session.book_id == book_id:
        with session._lock:
            session.stop_locked()

    updated = next(
        (
            c
            for c in store.get_characters(book_id)
            if c.get("id") == character_id
        ),
        None,
    )
    return updated or {"id": character_id}


@router.post(
    "/books/{book_id}/segments/{segment_id}/speaker",
    dependencies=[Depends(require_token)],
)
async def assign_segment_speaker(
    book_id: str,
    segment_id: str,
    body: AssignSpeakerBody,
):
    """人工指定对白段归属（mode=character 按 id；new 新建角色；clear 清除）。

    镜像 GUI：repo.resolve_segment(segment_id) → update_segment_attribution
    (source='manual')；人工归属在后续重分析中不会被覆盖。
    """
    store = _require_book(book_id)
    from services.manual_overrides import ManualOverrideError, ManualOverrideService
    from storage.repository import AnalysisRepository

    repo = AnalysisRepository(store.db_path)
    try:
        service = ManualOverrideService(repo)
        if body.mode == "clear":
            service.clear_speaker(book_id, segment_id)
        elif body.mode == "character":
            if body.characterId is None:
                raise HTTPException(status_code=400, detail="缺少 characterId")
            try:
                service.set_speaker(book_id, segment_id, body.characterId)
            except ManualOverrideError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        elif body.mode == "new":
            name = (body.name or "").strip()
            if not name:
                raise HTTPException(status_code=400, detail="角色名不能为空")
            cid = repo.get_or_create_character(book_id, name, canonical_name=name)
            try:
                service.set_speaker(book_id, segment_id, cid)
            except ManualOverrideError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
    finally:
        repo.close()

    # 归属变化影响章节视图底色，广播让客户端刷新当前章
    from ..hub import get_hub

    get_hub().publish("characters_updated", {"bookId": book_id})
    get_hub().publish("chapters_changed", {"bookId": book_id})
    return {"ok": True}
