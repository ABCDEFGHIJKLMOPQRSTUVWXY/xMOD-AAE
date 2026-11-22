# -*- coding: utf-8 -*-
"""角色分析端点：start（全量）/ reanalyze（局部）/ cancel / status。

进度经 SSE ``analysis_progress``；完成后服务端复刻 GUI ``_on_analysis_finished``
（assign_voice 跳过已配音、upsert 画像、结构化 voice_map 含旁白设置），并推
``characters_updated`` 与 ``chapters_changed``。重复启动返回 409。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..analysis_jobs import JobConflictError, get_manager
from ..auth import require_token

router = APIRouter(prefix="/api/analysis", tags=["analysis"])


class StartBody(BaseModel):
    bookId: str


class ReanalyzeBody(BaseModel):
    bookId: str
    segmentIds: list[str] = Field(default_factory=list)


@router.post("/start", dependencies=[Depends(require_token)])
async def start_analysis(body: StartBody):
    manager = get_manager()
    try:
        job = manager.start_full(body.bookId)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "state": "running",
        "phase": job.state,
        "jobId": job.job_id,
        "kind": job.kind,
        "bookId": job.book_id,
    }


@router.post("/reanalyze", dependencies=[Depends(require_token)])
async def reanalyze(body: ReanalyzeBody):
    manager = get_manager()
    if not body.segmentIds:
        raise HTTPException(status_code=400, detail="segmentIds 不能为空")
    try:
        job = manager.start_reanalyze(body.bookId, body.segmentIds)
    except JobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "state": "running",
        "phase": job.state,
        "jobId": job.job_id,
        "kind": job.kind,
        "bookId": body.bookId,
        "segmentIds": body.segmentIds,
    }


@router.post("/cancel", dependencies=[Depends(require_token)])
async def cancel_analysis():
    manager = get_manager()
    manager.cancel()
    return manager.status()


@router.get("/status", dependencies=[Depends(require_token)])
async def analysis_status():
    return get_manager().status()
