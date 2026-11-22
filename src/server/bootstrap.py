# -*- coding: utf-8 -*-
"""确保 repo 根与 ``src/`` 在 ``sys.path`` 上（与 tests/conftest.py 一致）。

后端逻辑全部以 ``from config import ...`` / ``from character_engine ...``
这类不带包前缀的方式 import，因此任何直接运行入口（``python -m src.server.run``、
``python scripts/dev_server.py``、uvicorn 直启）都必须先注入这两个路径。
重复调用安全。
"""
from __future__ import annotations

import os
import sys


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def ensure_paths() -> None:
    root = _repo_root()
    src = os.path.join(root, "src")
    for path in (src, root):
        if path not in sys.path:
            sys.path.insert(0, path)
