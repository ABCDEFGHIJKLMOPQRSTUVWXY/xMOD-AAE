# -*- coding: utf-8 -*-
"""设置端点（密钥遮蔽 + 驱动切换 reconfigure + LLM 测试连接）。

GET 永不回传明文密钥：``mimo_api_key``/``llm_api_key`` 一律返回空串 +
``has_mimo_api_key``/``has_llm_api_key`` 布尔。PUT 的空值表示清除
（secret 走 secret_store.clear_secret，非 secret 写 settings 表）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from services.settings_service import SettingsService, SettingsValidationError
from ..hub import get_hub

from ..auth import require_token
from ..contracts import (
    ContractError,
    ErrorCode,
    LlmTestBody,
    LlmTestResponse,
    SettingsBody,
    SettingsPatchResult,
    SettingsView,
)
from ..deps import get_deps, invalidate_playback_plan

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _store():
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return deps.store


def _service() -> SettingsService:
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return SettingsService(
        deps, emit=get_hub().publish, invalidate_plan=invalidate_playback_plan
    )


@router.get("", dependencies=[Depends(require_token)], response_model=SettingsView)
async def get_settings():
    """GET 永不回明文密钥：只给空串 + has_* 布尔（契约 §8）。"""
    return _service().masked()


@router.put("", dependencies=[Depends(require_token)], response_model=SettingsPatchResult)
async def put_settings(body: SettingsBody):
    """patch 语义：只写出现的键；校验失败整包拒绝；凭据失败逐键报告并回滚。"""
    service = _service()
    try:
        outcome = service.apply(body.settings)
    except SettingsValidationError as exc:
        raise ContractError(ErrorCode.invalid_request, str(exc), entity_id="settings") from exc
    return {
        "applied": outcome.applied,
        "rejected": outcome.rejected,
        "settings": service.masked(),
    }


@router.post(
    "/llm/test",
    dependencies=[Depends(require_token)],
    response_model=LlmTestResponse,
)
async def test_llm(body: LlmTestBody):
    """测试 LLM 连接：ollama 分支探测本地；cloud 分支发起最小 chat 请求。

    文案与 GUI 对齐：Ollama 成功/失败、云端端点路径错误 404、缺配置提示。
    """
    import httpx

    store = _store()
    mode = body.mode or store.get_setting("llm_mode", "ollama")

    if mode == "ollama":
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0)) as client:
                resp = client.get("http://localhost:11434/api/tags")
                if resp.status_code == 200:
                    return {"ok": True, "message": "Ollama 连接成功"}
                return {
                    "ok": False,
                    "message": f"Ollama 返回错误：HTTP {resp.status_code}",
                }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"Ollama 连接失败：{exc}"}

    endpoint = body.endpoint or store.get_setting("llm_endpoint", "")
    api_key = body.apiKey or store.get_setting("llm_api_key", "")
    model = body.model or store.get_setting("llm_model", "") or "gpt-4o-mini"
    if not endpoint or not api_key:
        raise HTTPException(status_code=400, detail="请填写 API 端点和密钥")
    try:
        with httpx.Client(timeout=httpx.Timeout(10.0)) as client:
            resp = client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                },
            )
            if resp.status_code == 200:
                return {"ok": True, "message": "云端 API 连接成功"}
            if resp.status_code == 404:
                return {
                    "ok": False,
                    "message": "端点路径有误：需要完整 /chat/completions 地址，而不是基础 URL",
                }
            return {"ok": False, "message": f"API 错误：HTTP {resp.status_code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"API 连接失败：{exc}"}
