import os

# 数据目录注入点：设置后 books/cache/store.db/secrets.json 全部落到该根目录。
# 测试与多实例场景用它隔离，避免读写真实 %APPDATA%/xMOD-AAE。
DATA_DIR_ENV = "XMOD_AAE_DATA_DIR"


def get_app_data_dir() -> str:
    """应用数据根目录：``XMOD_AAE_DATA_DIR`` 优先，否则 ``%APPDATA%/xMOD-AAE``。"""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        path = os.path.abspath(os.path.expanduser(override))
    else:
        appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
        path = os.path.join(appdata, "xMOD-AAE")
    os.makedirs(path, exist_ok=True)
    return path


def get_books_dir() -> str:
    path = os.path.join(get_app_data_dir(), "books")
    os.makedirs(path, exist_ok=True)
    return path


def get_cache_dir() -> str:
    path = os.path.join(get_app_data_dir(), "cache")
    os.makedirs(path, exist_ok=True)
    return path


def get_db_path() -> str:
    return os.path.join(get_app_data_dir(), "store.db")


# ── V2 分析参数默认值（参考文档 §32；实际存 settings 表键值）─────────
V2_CONFIG_DEFAULTS: dict[str, str] = {
    "chunk_target_size": "5000",
    "chunk_min_size": "3000",
    "chunk_max_size": "6500",
    "overlap_size": "500",
    "budget_tokens": "2000",
    "active_character_limit": "20",
    "confidence_threshold": "0.8",
    # 中文 1 字 ≈ 1 token 的近似系数（deepseek/claude 类模型实际约 0.6-0.8）
    "token_per_char": "1.0",
}


def get_v2_config(store) -> dict[str, str]:
    """从 settings 表读取 V2 参数，缺失时回落到默认值。"""
    return {
        key: store.get_setting(key, default)
        for key, default in V2_CONFIG_DEFAULTS.items()
    }


def get_v2_int(store, key: str, default: int = 0) -> int:
    try:
        return int(store.get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def get_v2_float(store, key: str, default: float = 0.0) -> float:
    try:
        return float(store.get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default
