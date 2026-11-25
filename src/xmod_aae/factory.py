# -*- coding: utf-8 -*-
"""组合根：把「数据目录 / 静态资源 / FastAPI 应用」装到一起（P3-02）。

``create_app`` 是唯一受支持的建应用入口；旧入口（``src/server/run.py``、
``scripts/dev_server.py``）只做参数转发，不再各自拼装。
"""
from __future__ import annotations

import os
from typing import Any

from . import paths


def configure_environment(
    data_dir: str | None = None, web_dist: str | None = None
) -> None:
    """把命令行参数落到环境变量（config.get_app_data_dir 每次调用都重读）。"""
    if data_dir:
        os.environ["XMOD_AAE_DATA_DIR"] = os.path.abspath(os.path.expanduser(data_dir))
    if web_dist:
        os.environ[paths.ENV_WEB_DIST] = os.path.abspath(os.path.expanduser(web_dist))


def create_app(
    config: Any = None,
    data_dir: str | None = None,
    cache_dir: str | None = None,
    web_dist: str | None = None,
):
    """构建 FastAPI 应用。

    Args:
        config: ``server.config.ServerConfig``；None 用全局单例。
        data_dir: 数据根目录（books/cache/store.db/secrets.json 都落在这里）；
            给出时同时推导 db_path 与 cache_dir。
        cache_dir: 显式缓存目录（测试注入用）。
        web_dist: 前端产物目录覆盖（等价于设置 XMOD_AAE_WEB_DIST）。
    """
    configure_environment(data_dir=data_dir, web_dist=web_dist)

    from config import get_cache_dir, get_db_path
    from server.app import create_app as _create_app

    if data_dir:
        db_path = get_db_path()
        cache_dir = cache_dir or get_cache_dir()
    else:
        db_path = None
    return _create_app(config=config, db_path=db_path, cache_dir=cache_dir)


def describe_environment() -> dict[str, Any]:
    """``--check`` 的自检信息：不建应用、不连库。"""
    from config import get_books_dir, get_cache_dir, get_app_data_dir, get_db_path

    from . import __version__

    dist = paths.web_dist_dir()
    return {
        "package": "xmod_aae",
        "version": __version__,
        "packageRoot": str(paths.package_root()),
        "repoRoot": None if paths.repo_root() is None else str(paths.repo_root()),
        "dataDir": get_app_data_dir(),
        "booksDir": get_books_dir(),
        "cacheDir": get_cache_dir(),
        "dbPath": get_db_path(),
        "webDist": str(dist),
        "webDistExists": (dist / "index.html").is_file(),
        "webDistSource": paths.web_dist_source(),
    }
