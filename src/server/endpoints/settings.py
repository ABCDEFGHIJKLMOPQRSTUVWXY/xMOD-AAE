# -*- coding: utf-8 -*-
"""设置端点（密钥遮蔽 + 驱动切换 reconfigure + LLM 测试连接）。

GET 永不回传明文密钥：``mimo_api_key``/``llm_api_key`` 一律返回空串 +
``has_mimo_api_key``/``has_llm_api_key`` 布尔。PUT 的空值表示清除
（secret 走 secret_store.clear_secret，非 secret 写 settings 表）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from secret_store import clear_secret, is_secret_key, set_secret

from ..auth import require_token
from ..deps import get_deps

router = APIRouter(prefix="/api/settings", tags=["settings"])

_SECRET_KEYS = ("mimo_api_key", "llm_api_key")


class SettingsBody(BaseModel):
    settings: dict[str, str]


class LlmTestBody(BaseModel):
    mode: str = ""  # ollama | cloud（缺省按已存 llm_mode）
    endpoint: str = ""
    model: str = ""
    apiKey: str = ""


def _store():
    deps = get_deps()
    if deps.store is None:
        raise HTTPException(status_code=503, detail="存储未初始化")
    return deps.store


def _mask(settings: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in settings.items():
        if is_secret_key(key):
            continue
        out[key] = value
    out["mimo_api_key"] = ""
    out["llm_api_key"] = ""
    out["has_mimo_api_key"] = bool(settings.get("mimo_api_key"))
    out["has_llm_api_key"] = bool(settings.get("llm_api_key"))
    return out


@router.get("", dependencies=[Depends(require_token)])
async def get_settings():
    settings = _store().get_all_settings()
    return _mask(settings)


@router.put("", dependencies=[Depends(require_token)])
async def put_settings(body: SettingsBody):
    store = _store()
    deps = get_deps()
    for key, value in body.settings.items():
        value = value or ""
        if is_secret_key(key):
            if not value:
                clear_secret(key)
            else:
                set_secret(key, value)
            continue
        store.set_setting(key, value)

    _apply_driver_if_changed(deps, body.settings)
    from ..hub import get_hub

    get_hub().publish("settings_changed", None)
    return _mask(store.get_all_settings())


def _apply_driver_if_changed(deps, new_settings: dict[str, str]) -> None:
    """tts_driver 变更后：更新 current 驱动、重配会话合成环境并停播。"""
    if "tts_driver" not in new_settings:
        return
    new_driver = deps.driver_manager.get_driver(new_settings["tts_driver"])
    if new_driver is None:
        return
    deps.current_driver_id = new_driver.id
    session = deps.playback
    if session is not None:
        session.configure(deps.cache_manager, deps.driver_manager, new_driver.id)
        with session._lock:
            session.stop_locked()


@router.post("/llm/test", dependencies=[Depends(require_token)])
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
