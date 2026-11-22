# -*- coding: utf-8 -*-
"""Token 校验依赖（FastAPI）。

浏览器本地访问 127.0.0.1；token 经 HTTP 头（fetch）或查询参数（EventSource
无法自定义头）传递。未配置 token（空）时放行——便于开发期裸连调试。
"""
from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Query, Request

from .config import get_config


def _token_matches(actual: str, expected: str) -> bool:
    if not expected:
        return True
    if not actual:
        return False
    return hmac.compare_digest(actual.encode("utf-8"), expected.encode("utf-8"))


async def require_token(
    request: Request,
    token: str | None = Query(default=None, description="一次性 token（SSE 用）"),
) -> None:
    header = request.headers.get("X-Auth-Token", "")
    provided = header or token or ""
    cfg = getattr(request.app.state, "xmod_config", None) or get_config()
    if not _token_matches(provided, cfg.token):
        raise HTTPException(status_code=401, detail="unauthorized")


# 便捷别名：端点里写 ``auth: None = Depends(require_token)``
Auth = Depends(require_token)
