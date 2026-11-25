# -*- coding: utf-8 -*-
"""安装位置与静态资源查找（P3-02）。

组合根不依赖 cwd，也不依赖「源码树恰好在这个相对位置」：

1. ``XMOD_AAE_WEB_DIST`` 环境变量（显式覆盖，最高优先）；
2. 包内 ``xmod_aae/web_dist``（生产打包位置：发布时把 ``web/dist`` 拷进来）；
3. 源码树里的 ``<repo>/web/dist``（可编辑安装与开发期）。

同一个解析结果对 ``--check``、服务端静态托管和测试可见，避免三处各写一套。
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_WEB_DIST = "XMOD_AAE_WEB_DIST"


def package_root() -> Path:
    """``xmod_aae`` 包目录（源码树为 ``src/xmod_aae``，安装后为 site-packages 下同名目录）。"""
    return Path(__file__).resolve().parent


def repo_root() -> Path | None:
    """源码树根目录；装在 site-packages 时返回 None。"""
    candidate = package_root().parent.parent
    if (candidate / "web").is_dir() or (candidate / "src").is_dir():
        return candidate
    return None


def bundled_web_dist() -> Path:
    return package_root() / "web_dist"


def web_dist_dir() -> Path:
    """前端构建产物目录（可能不存在：未构建/未打包时服务端退化为纯 API）。"""
    override = os.environ.get(ENV_WEB_DIST)
    if override:
        return Path(os.path.abspath(os.path.expanduser(override)))
    bundled = bundled_web_dist()
    if (bundled / "index.html").is_file():
        return bundled
    root = repo_root()
    if root is not None:
        return root / "web" / "dist"
    return bundled


def web_dist_source() -> str:
    """静态资源的解析来源：env / package / source-tree / missing。

    web_dist_dir() 在什么都找不到时仍返回 package 位置（便于报错时给出预期
    路径）；这里只回答「实际用的是哪一种」，供 --check 与启动诊断展示。
    """
    if os.environ.get(ENV_WEB_DIST):
        return "env"
    if (bundled_web_dist() / "index.html").is_file():
        return "package"
    root = repo_root()
    if root is not None and (root / "web" / "dist" / "index.html").is_file():
        return "source-tree"
    return "missing"
