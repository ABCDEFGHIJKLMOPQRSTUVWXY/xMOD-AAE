# -*- coding: utf-8 -*-
"""路由登记与遍历工具（P3-01 起，P3-02 修正嵌套路由遍历）。

FastAPI 0.141 的 ``include_router`` 不再把子路由拍平进 ``app.routes``，而是挂
``_IncludedRouter```。只用 ``app.routes``` 做覆盖检查会静默漏掉全部端点，因此：

- :func:`iter_declared_routes` 从端点模块的 router 取「声明了什么」；
- :func:`iter_app_api_routes` 递归从 app 取「实际挂上了什么」；
两端数量/集合必须一致，否则覆盖检查形同虚设。
"""
from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute


def _endpoint_modules() -> tuple[Any, ...]:
    from ..endpoints import (  # noqa: PLC0415 - 延迟导入，避免契约模块被端点依赖
        analysis,
        books,
        cache,
        characters,
        chapters,
        playback,
        settings,
        studio,
        voices,
    )

    return (
        books,
        chapters,
        characters,
        playback,
        analysis,
        settings,
        voices,
        cache,
        studio,
    )


def iter_declared_routes() -> list[APIRoute]:
    """端点模块里声明过的全部 APIRoute（顺序与 create_app 的 include 顺序一致）。"""
    routes: list[APIRoute] = []
    for module in _endpoint_modules():
        routes.extend(
            route for route in module.router.routes if isinstance(route, APIRoute)
        )
    return routes


def iter_app_api_routes(app: Any) -> list[APIRoute]:
    """从 app 递归取出所有 /api 路由（兼容拍平与 _IncludedRouter 两种形态）。"""
    found: list[APIRoute] = []
    pending = list(getattr(app, "routes", []))
    while pending:
        route = pending.pop(0)
        nested = getattr(route, "original_router", None)
        if nested is None:
            nested = getattr(route, "router", None)
        nested_routes = getattr(nested, "routes", None) if nested is not None else None
        if nested_routes is None:
            nested_routes = getattr(route, "routes", None)
        if nested_routes is not None and not isinstance(route, APIRoute):
            pending.extend(nested_routes)
            continue
        path = getattr(route, "path", "")
        if isinstance(route, APIRoute) and path.startswith("/api"):
            found.append(route)
    return found
