# -*- coding: utf-8 -*-
"""FastAPI 应用工厂。

- 组装进程级单例（:mod:`.deps`）与 SSE hub；
- ``/api`` 前缀下挂健康检查与后续各端点路由；
- 静态托管 ``web/dist``（SPA history 回退 index.html）。

正式入口走 ``xmod_aae.cli``（安装后顶层模块已在 site-packages）；仓库内调试脚本
自行把 ``src/`` 放进 ``sys.path``（P5-06 删除了旧的 bootstrap/run 适配）。
"""
from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .auth import require_token
from .config import ServerConfig, get_config, get_web_dist_dir
from .contracts import (
    CONTRACT_PATH,
    CONTRACT_VERSION,
    GROUPS,
    LEGACY_CLIENTS_ALLOWED,
    ErrorCode,
    HealthResponse,
    ContractInfo,
    error_body,
    install_error_handlers,
    install_version_guard,
    make_api_error,
    schema_digest,
)
from .deps import get_deps
from .hub import iterate_events


def _make_token(length: int = 32) -> str:
    return secrets.token_urlsafe(length)


def create_app(
    config: "ServerConfig | None" = None,
    db_path: str | None = None,
    cache_dir: str | None = None,
) -> FastAPI:
    """Build the FastAPI application.

    Args:
        config: Optional :class:`ServerConfig`; defaults to the module-global
            config (populated by ``run.py`` / ``dev_server.py``).
        db_path / cache_dir: 覆盖依赖单例的数据/缓存目录（测试注入 tmp，
            缺省走 ``src/config`` 的默认路径）。
    """
    cfg = config or get_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from .deps import init_deps
        from .lifecycle import InstanceLock, InstanceLockError

        # 单实例锁：只在用默认数据目录时启用（测试/嵌入方显式注入 db_path 时跳过）。
        lock = None
        if db_path is None and not os.environ.get("XMOD_AAE_NO_INSTANCE_LOCK"):
            try:
                lock = InstanceLock(cfg.data_dir).acquire()
            except InstanceLockError as exc:
                raise RuntimeError(str(exc)) from exc
        app.state.instance_lock = lock
        init_deps(db_path=db_path, cache_dir=cache_dir)
        try:
            yield
        finally:
            # 退出：取消分析并有界等待，然后关停播放与连接（失败不让退出卡住）
            try:
                from .analysis_jobs import get_manager

                get_manager().shutdown(timeout=5.0)
            except Exception:  # noqa: BLE001
                pass
            from .deps import shutdown_deps

            shutdown_deps()
            if lock is not None:
                lock.release()

    app = FastAPI(
        title="xMOD-AAE Web Server",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # 本地单机服务，不暴露 schema
    )
    app.state.xmod_config = cfg

    # ── 契约层（P3-01）：统一错误信封 + 版本守卫 ────────────────
    install_error_handlers(app)
    install_version_guard(app)

    # ── 端点路由（token 鉴权见各 router）────────────────────────
    from .endpoints.analysis import router as analysis_router
    from .endpoints.books import router as books_router
    from .endpoints.cache import router as cache_router
    from .endpoints.characters import router as characters_router
    from .endpoints.chapters import router as chapters_router
    from .endpoints.playback import router as playback_router
    from .endpoints.settings import router as settings_router
    from .endpoints.studio import router as studio_router
    from .endpoints.voices import router as voices_router

    app.include_router(books_router)
    app.include_router(chapters_router)
    app.include_router(characters_router)
    app.include_router(playback_router)
    app.include_router(analysis_router)
    app.include_router(settings_router)
    app.include_router(voices_router)
    app.include_router(cache_router)
    app.include_router(studio_router)

    # ── 健康/元信息（无需鉴权，供 run.py 探测端口就绪）────────────
    @app.get("/api/health", response_model=HealthResponse)
    async def health():
        deps = get_deps()
        return {
            "status": "ok",
            "driver": deps.current_driver_id,
            "db": os.path.basename(deps.store.db_path) if deps.store else None,
        }

    # ── 契约元信息（P3-01）：客户端自检版本与 schema 摘要 ──────────
    @app.get(CONTRACT_PATH, dependencies=[Depends(require_token)], response_model=ContractInfo)
    async def contract_info():
        return {
            "version": CONTRACT_VERSION,
            "schemaDigest": schema_digest(),
            "groups": list(GROUPS),
            "legacyClientsAllowed": LEGACY_CLIENTS_ALLOWED,
        }

    # ── SSE 事件流（token 走查询参数）────────────────────────────
    @app.get("/api/events", dependencies=[Depends(require_token)])
    async def events():
        return StreamingResponse(
            iterate_events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ── 静态托管 web/dist（SPA history 回退）─────────────────────
    dist: Path = get_web_dist_dir()
    if dist.is_dir():
        dist_root = dist.resolve()
        assets = dist_root / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        def _not_found() -> JSONResponse:
            body = error_body(make_api_error(ErrorCode.not_found, "not found"))
            return JSONResponse(body, status_code=404)

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith("api/"):
                return _not_found()
            target = (dist_root / full_path).resolve() if full_path else dist_root
            # 防止 path traversal 逃出 dist：按路径分量判断，不能用字符串前缀
            # （web/dist_evil 以 web/dist 为前缀，却不在 dist 目录内）
            try:
                target.relative_to(dist_root)
            except ValueError:
                return _not_found()
            if target.is_file():
                return FileResponse(target)
            return FileResponse(dist_root / "index.html")

    return app


def create_dev_app() -> FastAPI:
    """开发期固定端口入口（scripts/dev_server.py 用）。

    若 config 单例已被外部（测试/脚本）显式 set_config()，则沿用该配置；
    否则生成一次随机 token。
    """
    cfg = get_config()
    if not cfg.token:
        from .config import set_config

        cfg = ServerConfig(
            host="127.0.0.1",
            port=8765,
            token=_make_token(),
            open_browser=False,
        )
        set_config(cfg)
    return create_app(cfg)
