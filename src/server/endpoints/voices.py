# -*- coding: utf-8 -*-
"""音色列表端点：驱动列表 + 各驱动可用音色。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..auth import require_token
from ..contracts import DriverVoicesResponse, VoiceDriversResponse
from ..deps import get_deps

router = APIRouter(prefix="/api/voices", tags=["voices"])


def _deps():
    deps = get_deps()
    if deps.driver_manager is None:
        raise HTTPException(status_code=503, detail="驱动未初始化")
    return deps


@router.get("", dependencies=[Depends(require_token)], response_model=VoiceDriversResponse)
async def voice_drivers():
    deps = _deps()
    drivers = []
    for driver in deps.driver_manager.list_drivers():
        voices = driver.get_voices() if hasattr(driver, "get_voices") else []
        drivers.append(
            {
                "id": driver.id,
                "voiceCount": len(voices),
                "defaultNarratorVoice": driver.get_default_narrator_voice(),
            }
        )
    return {
        "current": deps.current_driver_id,
        "drivers": drivers,
    }


@router.get(
    "/{driver_id}",
    dependencies=[Depends(require_token)],
    response_model=DriverVoicesResponse,
)
async def driver_voices(driver_id: str):
    deps = _deps()
    driver = deps.driver_manager.get_driver(driver_id)
    if driver is None:
        raise HTTPException(status_code=404, detail=f"驱动不存在: {driver_id}")
    voices = driver.get_voices() if hasattr(driver, "get_voices") else []
    return {
        "id": driver.id,
        "defaultNarratorVoice": driver.get_default_narrator_voice(),
        "voices": voices,
    }
