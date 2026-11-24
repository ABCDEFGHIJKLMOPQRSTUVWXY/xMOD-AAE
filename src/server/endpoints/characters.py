# -*- coding: utf-8 -*-
"""角色端点：列表、音色更新、段级人工归属。

P3-04 起只做错误映射：校验与写入全在 ``services.character_voice_service``
（自动分配只填空、人工覆盖事务化、改名不丢声音）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from services.character_voice_service import (
    CharacterConflictError,
    CharacterNotFoundError,
    CharacterVoiceError,
)

from ..auth import require_token
from ..contracts import (
    AssignSpeakerBody,
    AutoAssignResult,
    Character,
    MappingPendingItem,
    OkResponse,
    RenameCharacterBody,
    VoiceBody,
)
from ..deps import get_character_voice_service, get_deps

router = APIRouter(prefix="/api", tags=["characters"])


def _call(handler):
    """统一把服务层异常映射成 HTTP（信封由 P3-01 的处理器补全）。"""
    try:
        return handler(get_character_voice_service())
    except CharacterNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CharacterConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CharacterVoiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/books/{book_id}/characters",
    dependencies=[Depends(require_token)],
    response_model=list[Character],
)
async def list_characters(book_id: str):
    return _call(lambda service: service.list_characters(book_id))


@router.put(
    "/books/{book_id}/characters/{character_id}/voice",
    dependencies=[Depends(require_token)],
    response_model=Character,
)
async def update_character_voice(
    book_id: str,
    character_id: int,
    body: VoiceBody,
):
    """改角色音色：整体校验后写 characters + voice_map，播放中则停播。"""
    return _call(
        lambda service: service.update_voice(
            book_id, character_id, body.driver, body.voiceId, body.voiceParams
        )
    )


@router.put(
    "/books/{book_id}/characters/{character_id}/name",
    dependencies=[Depends(require_token)],
    response_model=Character,
)
async def rename_character(
    book_id: str,
    character_id: int,
    body: RenameCharacterBody,
):
    """改名：角色 ID 与音色不变，只改显示名并迁移 voice_map 键。"""
    return _call(
        lambda service: service.rename_character(book_id, character_id, body.name)
    )


@router.post(
    "/books/{book_id}/characters/auto-assign",
    dependencies=[Depends(require_token)],
    response_model=AutoAssignResult,
)
async def auto_assign_characters(book_id: str):
    """自动配音：只填尚未配音的角色，绝不覆盖人工选择。"""
    return _call(lambda service: service.auto_assign_missing(book_id))


@router.get(
    "/books/{book_id}/mapping-pending",
    dependencies=[Depends(require_token)],
    response_model=list[MappingPendingItem],
)
async def list_mapping_pending(book_id: str, revisionId: str | None = None):
    """迁移待确认记录：默认看读侧修订，可按 revisionId 覆盖。"""
    deps = get_deps()
    if deps.store is None or deps.store.get_book(book_id) is None:
        raise HTTPException(status_code=404, detail=f"书籍不存在: {book_id}")
    repo = deps.analysis_repo
    if repo is None:
        return []
    target = (revisionId or "").strip()
    if not target:
        reading = repo.get_reading_revision(book_id)
        target = (reading or {}).get("revision_id") or ""
    from services.mapping_service import MappingPendingService

    return MappingPendingService(repo).list(book_id, target or None)


@router.post(
    "/books/{book_id}/segments/{segment_id}/speaker",
    dependencies=[Depends(require_token)],
    response_model=OkResponse,
)
async def assign_segment_speaker(
    book_id: str,
    segment_id: str,
    body: AssignSpeakerBody,
):
    """人工指定对白段归属（mode=character 按 id；new 新建角色；clear 清除）。"""
    _call(
        lambda service: service.assign_speaker(
            book_id, segment_id, body.mode, body.characterId, body.name
        )
    )
    return {"ok": True}
