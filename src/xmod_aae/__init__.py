# -*- coding: utf-8 -*-
"""xMOD-AAE 正式包入口（P3-02 起）。

- ``python -m xmod_aae --check``：不启动服务，打印数据目录/静态资源/契约版本自检；
- ``python -m xmod_aae``（或安装后的 ``xmod-aae``）：起本地 FastAPI 服务。

导入约定：本模块**不导入** server/tts_engine/PyQt6/pygame，保证
``import xmod_aae`` 在任何环境都只是拿版本号；应用工厂走 :func:`create_app`
惰性导入，桌面端（``src/ui``、``src/player``）不在核心依赖图上。
"""
from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__", "create_app"]


def create_app(*args, **kwargs):
    """惰性转发到 :func:`xmod_aae.factory.create_app`（延迟导入 fastapi/server）。"""
    from .factory import create_app as _create_app

    return _create_app(*args, **kwargs)
