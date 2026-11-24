# -*- coding: utf-8 -*-
"""TTS 缓存端点：信息统计与清空（.mp3/.wav）。"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException

from ..auth import require_token
from ..contracts import CacheClearResponse, CacheInfo
from ..deps import get_deps

router = APIRouter(prefix="/api/cache", tags=["cache"])


def _cache():
    deps = get_deps()
    if deps.cache_manager is None:
        raise HTTPException(status_code=503, detail="缓存未初始化")
    return deps.cache_manager


def _stat(cache) -> tuple[int, float]:
    count = 0
    total = 0.0
    for entry in os.listdir(cache.cache_dir):
        if not cache._is_cache_file(entry):
            continue
        full = os.path.join(cache.cache_dir, entry)
        try:
            total += os.path.getsize(full)
            count += 1
        except OSError:
            pass
    return count, total / (1024 * 1024)


@router.get("/info", dependencies=[Depends(require_token)], response_model=CacheInfo)
async def cache_info():
    cache = _cache()
    # 查看缓存即执行一次上限淘汰：Web 端此前无处触发 enforce_size_limit，
    # 设置里的 max_size_mb 形同无效（缓存无界增长）。
    try:
        cache.enforce_size_limit()
    except OSError:
        pass  # 只读/权限异常不得让统计接口失败
    count, size_mb = _stat(cache)
    return {
        "dir": cache.cache_dir,
        "files": count,
        "sizeMb": round(size_mb, 2),
        "maxSizeMb": cache.max_size_mb,
    }


@router.post(
    "/clear",
    dependencies=[Depends(require_token)],
    response_model=CacheClearResponse,
)
async def clear_cache():
    cache = _cache()
    count, _ = _stat(cache)
    cache.clear_cache()
    return {"cleared": count}
