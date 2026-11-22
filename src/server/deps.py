# -*- coding: utf-8 -*-
"""服务端单例依赖（单一进程内的 store / driver_manager / cache_manager）。

GUI 共享同一份 CharacterStore + DriverManager + CacheManager；服务端进程
内也保持「每进程一套、端点与后台任务共用」的语义。由 FastAPI lifespan
调用 :func:`init_deps` 初始化一次（缺省路径下亦可惰性初始化）。
"""
from __future__ import annotations

from character_engine.character_store import CharacterStore
from config import get_cache_dir, get_db_path
from services.analysis_service import AnalysisService
from storage.repository import AnalysisRepository
from tts_engine.cache_manager import CacheManager
from tts_engine.drivers import create_driver_manager
from tts_engine.drivers.manager import DriverManager


_DEFAULT_CACHE_LIMIT_MB = 500


def _cache_limit_mb(store) -> int:
    """settings 的 ``cache_size_limit_mb``（GUI 设置对话框写入）→ MB 上限。

    解析失败或非正数一律回落 500MB，保证不会因脏设置把缓存上限设为 0
    而立刻删光刚合成的音频。
    """
    try:
        value = int(store.get_setting("cache_size_limit_mb", "") or 0)
    except (TypeError, ValueError):
        return _DEFAULT_CACHE_LIMIT_MB
    return value if value > 0 else _DEFAULT_CACHE_LIMIT_MB


class AppDeps:
    def __init__(self) -> None:
        self.store: CharacterStore | None = None
        self.driver_manager: DriverManager | None = None
        self.current_driver_id: str = "edge-tts"
        self.cache_manager: CacheManager | None = None
        self.analysis_service: AnalysisService | None = None
        self.analysis_repo: AnalysisRepository | None = None
        self.playback: "PlaybackSession | None" = None


_deps = AppDeps()


def init_deps(
    db_path: str | None = None,
    cache_dir: str | None = None,
    store: CharacterStore | None = None,
) -> AppDeps:
    """构造全部单例，返回 AppDeps 便于测试替换/直接取用。

    - store：缺省建在 ``src/config.get_db_path()``；也可直接传入（此时仍会
      执行 init_db 幂等建表）；
    - driver_manager：注册 edge-tts + mimo（create_driver_manager），
      当前驱动 id 取 settings 中的 ``tts_driver``；
    - cache_manager：缺省建在 ``src/config.get_cache_dir()``；
    - analysis_service：按 V2 settings 组装（AnalysisService.build）。
    """
    global _deps
    deps = _deps
    if deps.analysis_repo is not None:
        try:
            deps.analysis_repo.close()
        except Exception:
            pass
        deps.analysis_repo = None
    if store is not None:
        deps.store = store
    elif deps.store is None:
        deps.store = CharacterStore(db_path or get_db_path())
    deps.store.init_db()

    deps.driver_manager = create_driver_manager(
        get_settings=deps.store.get_setting,
        set_settings=deps.store.set_setting,
    )
    driver = deps.driver_manager.get_current_driver()
    deps.current_driver_id = driver.id if driver else "edge-tts"

    deps.cache_manager = CacheManager(
        cache_dir or get_cache_dir(),
        max_size_mb=_cache_limit_mb(deps.store),
    )

    repo = AnalysisRepository(deps.store.db_path)
    deps.analysis_repo = repo
    deps.analysis_service = AnalysisService.build(
        deps.store, repo, deps.store.get_all_settings()
    )

    from .hub import get_hub
    from .playback import PlaybackSession

    deps.playback = PlaybackSession(emit=get_hub().publish)
    deps.playback.configure(
        deps.cache_manager, deps.driver_manager, deps.current_driver_id
    )
    deps.playback._store = deps.store  # ack 起播时写进度
    return deps


def get_deps() -> AppDeps:
    """访问进程级单例；未显式 init_deps() 时按默认数据目录惰性初始化。"""
    if _deps.store is None:
        return init_deps()
    return _deps


def reset_deps() -> None:
    """测试用：关闭连接并清空单例，避免跨用例串状态。"""
    global _deps
    if _deps.playback is not None:
        try:
            _deps.playback.stop()
        except Exception:
            pass
    if _deps.analysis_repo is not None:
        try:
            _deps.analysis_repo.close()
        except Exception:
            pass
    if _deps.store is not None:
        try:
            _deps.store.close()
        except Exception:
            pass
    _deps = AppDeps()
