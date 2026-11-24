# -*- coding: utf-8 -*-
"""桌面过渡适配（P3-03）：让 Qt 用与 Web 完全相同的读侧实现。

Qt（过渡期）只需要 store/driver_manager/current_driver_id 三样东西就能构建
``ReaderService`` 的依赖，因此这里用一个轻量容器对接，避免把 ``AppDeps`` 反向
依赖进 UI 层。P5 删除 Qt 时本模块随之退役。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any


def reading_deps(store: Any, driver_manager: Any, current_driver_id: str) -> Any:
    """构造 ReaderService 需要的最小依赖容器。"""
    return SimpleNamespace(
        store=store,
        driver_manager=driver_manager,
        current_driver_id=current_driver_id or "",
    )


def open_book_for_ui(
    store: Any,
    driver_manager: Any,
    current_driver_id: str,
    book_id: str,
):
    """桌面端打开书籍：直接返回 ReaderService 的 ``BookData``（同一份读侧逻辑）。"""
    from server.reader_service import ReaderService

    return ReaderService(
        reading_deps(store, driver_manager, current_driver_id)
    ).open_book(book_id)
