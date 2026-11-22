# -*- coding: utf-8 -*-
"""Web 侧合成预载入口（薄转发到共享核心 tts_engine.preloader）。

设计：合成循环核心在 ``tts_engine/preloader.py``（PyQt ``ChunkQueue.run``
与无头 PlaybackSession 共用，避免语义漂移）；本模块按计划目录保留为
服务端侧引用点。
"""
from __future__ import annotations

from tts_engine.preloader import synthesize_range  # noqa: F401

__all__ = ["synthesize_range"]
