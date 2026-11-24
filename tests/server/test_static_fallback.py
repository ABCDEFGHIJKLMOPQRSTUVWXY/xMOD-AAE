# -*- coding: utf-8 -*-
"""静态托管安全边界：SPA 回退不得逃出 web/dist。

web/dist_evil 这类前缀相同的兄弟目录不是 dist 的子路径；
按字符串前缀判断会把它当成合法文件返回。
"""
from __future__ import annotations

import asyncio

import src.server.app as app_module
from src.server.app import create_app
from src.server.config import ServerConfig


def _spa_endpoint(app):
    for route in app.routes:
        if getattr(route, "path", "") == "/{full_path:path}":
            return route.endpoint
    raise AssertionError("未注册 SPA 回退路由")


def _build_app(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    evil = tmp_path / "dist_evil"
    evil.mkdir()
    (evil / "secret.txt").write_text("SECRET", encoding="utf-8")

    monkeypatch.setattr(app_module, "get_web_dist_dir", lambda: dist)
    app = create_app(
        ServerConfig(port=0, token=""),
        db_path=str(tmp_path / "store.db"),
        cache_dir=str(tmp_path / "cache"),
    )
    return app, dist


def test_spa_fallback_serves_file_inside_dist(tmp_path, monkeypatch):
    app, _dist = _build_app(tmp_path, monkeypatch)
    response = asyncio.run(_spa_endpoint(app)("index.html"))

    assert response.status_code == 200


def test_spa_fallback_rejects_sibling_directory(tmp_path, monkeypatch):
    """dist_evil 以 dist 为字符串前缀，但不是它的子目录。"""
    app, _dist = _build_app(tmp_path, monkeypatch)

    response = asyncio.run(_spa_endpoint(app)("../dist_evil/secret.txt"))

    assert response.status_code == 404
