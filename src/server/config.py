# -*- coding: utf-8 -*-
"""src/server 运行配置。

端口/一次性 token/路径由 run.py 在启动前写入全局单例，
app.py 只读这份配置构建 FastAPI 应用，便于端点测试直接注入。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from config import get_app_data_dir


def get_repo_root() -> Path:
    """仓库根目录 = src/server 的上三级（src/server/../..）。"""
    return Path(__file__).resolve().parent.parent.parent


def get_web_dist_dir() -> Path:
    """前端构建产物目录；未构建时可为空。

    P3-02 起由 :mod:``xmod_aae.paths`` 统一解析（环境变量 XMOD_AAE_WEB_DIST →
    包内 xmod_aae/web_dist → 源码树 web/dist），避免「cwd 变了就找不到静态资源」。
    """
    try:
        from xmod_aae.paths import web_dist_dir
    except ImportError:  # 只有 src/ 在路径上且未安装包时的兜底
        return get_repo_root() / "web" / "dist"
    return web_dist_dir()


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    open_browser: bool = False
    # 内置后端复用 src/config.py 的数据目录（books/cache/store.db）
    data_dir: str = field(default_factory=get_app_data_dir)


_config: ServerConfig = ServerConfig()


def set_config(config: ServerConfig) -> ServerConfig:
    """替换全局配置单例（幂等可重复调用）。"""
    global _config
    _config = config
    return _config


def get_config() -> ServerConfig:
    return _config
