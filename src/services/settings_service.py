# -*- coding: utf-8 -*-
"""设置服务（P3-05）：白名单校验、patch 语义、密钥三态与运行时副作用。

契约见 ``docs/contracts/REFACTOR_CONTRACTS.md`` §8：

- **白名单**：未知键拒绝（``invalid_request``），不再静默写库；
- **patch 语义**：只写请求里出现的键；``null``/``""`` 表示清除；
- **密钥**：``retain``（不出现 = 保留）/ ``set``（非空）/ ``clear``（空）；
  明文永不回读，只回 ``has_*`` 布尔；
- **不伪称跨系统原子**：SQLite 与系统凭据库不在同一事务里，凭据写失败时回滚已写的
  普通设置并在 ``rejected`` 里逐键报告；
- **副作用显式化**：缓存上限立即生效；播放相关键发布 ``playback_plan_invalidated``
  意图事件；LLM 配置只影响**后续**任务（在跑的任务用自己那份服务实例）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from secret_store import is_secret_key

SECRET_KEYS: tuple[str, ...] = ("llm_api_key", "mimo_api_key")

# 整数键 → (最小, 最大)
INT_KEYS: dict[str, tuple[int, int]] = {
    "cache_size_limit_mb": (64, 1_048_576),
    "chunk_target_size": (0, 1_000_000),
    "chunk_min_size": (0, 1_000_000),
    "chunk_max_size": (0, 1_000_000),
    "overlap_size": (0, 65_536),
    "budget_tokens": (0, 200_000),
    "active_character_limit": (0, 500),
}
# 浮点键 → (最小, 最大)
FLOAT_KEYS: dict[str, tuple[float, float]] = {
    "default_speed": (0.25, 3.0),
    "confidence_threshold": (0.0, 1.0),
    "token_per_char": (0.1, 10.0),
}
ENUM_KEYS: dict[str, tuple[str, ...]] = {
    "llm_mode": ("ollama", "cloud"),
    # P6-01：重分析收敛（证明下游输入未变就复用后文结果）。可关闭回到保守传播。
    "reanalysis_convergence": ("on", "off"),
    # P6-02：检索模式。hybrid 需要先建向量索引，缺索引/embedding 不可用时自动退回结构化。
    "retrieval_mode": ("structured", "hybrid"),
    # P6-03：高级知识抽取的逐项开关（事实/事件/关系）。关闭会改变计划指纹。
    "extract_facts": ("on", "off"),
    "extract_events": ("on", "off"),
    "extract_relationships": ("on", "off"),
}
TEXT_KEYS: tuple[str, ...] = (
    "llm_endpoint",
    "llm_model",
    "embedding_model",
    "narrator_voice",
    "ffmpeg_path",
)
# 需要是已注册驱动 id（或空串）
DRIVER_KEYS: tuple[str, ...] = ("tts_driver", "narrator_driver")
# JSON 对象字符串
JSON_KEYS: tuple[str, ...] = ("narrator_voice_params",)

# 影响「这一章该怎么合成」的键：变更即发布播放计划失效意图（P3-08 消费）。
# default_speed 只是浏览器端播放速率，不重合成，因此不在此列（契约 §6/P3-07）。
PLAYBACK_PLAN_KEYS: frozenset[str] = frozenset(
    {
        "tts_driver",
        "narrator_driver",
        "narrator_voice",
        "narrator_voice_params",
    }
)
LLM_KEYS: frozenset[str] = frozenset({"llm_mode", "llm_endpoint", "llm_model"})


class SettingsValidationError(ValueError):
    """整包校验失败：调用方应返回 400 invalid_request，且不写入任何键。"""

    def __init__(self, errors: Mapping[str, str]) -> None:
        self.errors = dict(errors)
        detail = "；".join(f"{key}: {reason}" for key, reason in self.errors.items())
        super().__init__(f"设置校验失败（未写入任何键）：{detail}")


@dataclass
class PatchOutcome:
    """一次 patch 的结果（``rejected`` 非空表示有键没写成，已回滚）。"""

    applied: list[str] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)


def allowed_keys() -> tuple[str, ...]:
    keys = set(INT_KEYS) | set(FLOAT_KEYS) | set(ENUM_KEYS) | set(TEXT_KEYS)
    keys |= set(DRIVER_KEYS) | set(JSON_KEYS) | set(SECRET_KEYS)
    return tuple(sorted(keys))


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _coerce_text(key: str, value: Any) -> str:
    text = str(value).strip()
    if key == "llm_endpoint" and text:
        if not (text.startswith("http://") or text.startswith("https://")):
            raise ValueError("需要 http(s) 完整地址")
    return text


def _coerce_int(_key: str, value: Any, bounds: tuple[int, int]) -> str:
    if isinstance(value, bool):
        raise ValueError("需要整数")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("需要整数") from exc
    low, high = bounds
    if not low <= number <= high:
        raise ValueError(f"允许范围 {low}..{high}")
    return str(number)


def _coerce_float(_key: str, value: Any, bounds: tuple[float, float]) -> str:
    if isinstance(value, bool):
        raise ValueError("需要数字")
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("需要数字") from exc
    low, high = bounds
    if not low <= number <= high:
        raise ValueError(f"允许范围 {low}..{high}")
    return str(number)


def _coerce_json(_key: str, value: Any) -> str:
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("需要 JSON 对象") from exc
    if not isinstance(parsed, dict):
        raise ValueError("需要 JSON 对象")
    return json.dumps(parsed, ensure_ascii=False, sort_keys=True)


def normalize_patch(
    patch: Mapping[str, Any], driver_ids: set[str] | None = None
) -> dict[str, str]:
    """校验并规范化整包 patch；任何一键不合法都抛 SettingsValidationError。"""
    if not isinstance(patch, Mapping):
        raise SettingsValidationError({"{body}": "settings 必须是对象"})

    errors: dict[str, str] = {}
    normalized: dict[str, str] = {}
    known = set(allowed_keys())

    for key, raw in patch.items():
        if key not in known:
            errors[key] = "未知设置键（不在白名单）"
            continue
        if is_secret_key(key):
            normalized[key] = "" if _is_blank(raw) else str(raw)
            continue
        if _is_blank(raw):
            normalized[key] = ""
            continue
        try:
            if key in INT_KEYS:
                normalized[key] = _coerce_int(key, raw, INT_KEYS[key])
            elif key in FLOAT_KEYS:
                normalized[key] = _coerce_float(key, raw, FLOAT_KEYS[key])
            elif key in ENUM_KEYS:
                text = str(raw).strip()
                if text not in ENUM_KEYS[key]:
                    raise ValueError("允许值 " + "/".join(ENUM_KEYS[key]))
                normalized[key] = text
            elif key in JSON_KEYS:
                normalized[key] = _coerce_json(key, raw)
            elif key in DRIVER_KEYS:
                text = str(raw).strip()
                if driver_ids is not None and text and text not in driver_ids:
                    raise ValueError("未知 TTS 驱动")
                normalized[key] = text
            else:
                normalized[key] = _coerce_text(key, raw)
        except ValueError as exc:
            errors[key] = str(exc)

    if errors:
        raise SettingsValidationError(errors)
    return normalized


class SettingsService:
    """设置读写的唯一入口（端点只做参数转发）。

    Args:
        deps: ``server.deps.AppDeps``（store/driver_manager/cache_manager/playback）。
        emit: ``(event, data)`` 事件发布器；默认丢弃。端点传 ``hub.publish``，
            服务层不直接依赖 server 包（避免 services → server 的反向依赖）。
    """

    def __init__(self, deps: Any, emit: Any = None, invalidate_plan: Any = None) -> None:
        self._deps = deps
        self._emit = emit or (lambda event, data=None: None)
        self._invalidate = invalidate_plan or (lambda reason="": {"rebuilt": False})

    # ── 读 ────────────────────────────────────────────────────────
    def masked(self) -> dict[str, str | bool]:
        """GET 形状：非密钥值 + 两个空串 + 两个 has_* 布尔（永不回明文）。"""
        settings = self._deps.store.get_all_settings()
        out: dict[str, str | bool] = {
            key: value for key, value in settings.items() if not is_secret_key(key)
        }
        out["mimo_api_key"] = ""
        out["llm_api_key"] = ""
        out["has_mimo_api_key"] = bool(settings.get("mimo_api_key"))
        out["has_llm_api_key"] = bool(settings.get("llm_api_key"))
        return out

    # ── 写 ────────────────────────────────────────────────────────
    def apply(self, patch: Mapping[str, Any]) -> PatchOutcome:
        store = self._deps.store
        driver_ids = {
            driver.id for driver in (self._deps.driver_manager.list_drivers())
        } if self._deps.driver_manager is not None else None
        normalized = normalize_patch(patch, driver_ids)  # 校验失败 → 400，未写入

        previous = {
            key: store.get_setting(key, "")
            for key in normalized
            if not is_secret_key(key)
        }

        # 第一阶段：普通设置（同一 SQLite 连接，逐条写；失败即整体回滚）
        try:
            for key, value in normalized.items():
                if is_secret_key(key):
                    continue
                store.set_setting(key, value)
        except Exception as exc:  # noqa: BLE001 - 写库失败要整体回滚
            self._restore(previous)
            return PatchOutcome(
                applied=[],
                rejected=[
                    {
                        "key": "{settings}",
                        "code": "internal",
                        "message": f"设置写入失败：{type(exc).__name__}",
                    }
                ],
            )

        # 第二阶段：密钥（系统凭据库/密钥文件，与 SQLite 不同事务）
        rejected: list[dict[str, str]] = []
        for key, value in normalized.items():
            if not is_secret_key(key):
                continue
            try:
                store.set_setting(key, value)
            except Exception as exc:  # noqa: BLE001 - 逐键报告，不假装原子成功
                rejected.append(
                    {
                        "key": key,
                        "code": "provider_unavailable",
                        "message": (
                            "凭据写入失败，可能已在系统凭据库留下部分状态："
                            f"{type(exc).__name__}"
                        ),
                    }
                )

        if rejected:
            # 普通设置回滚，避免「看起来保存成功」
            self._restore(previous)
            return PatchOutcome(applied=[], rejected=rejected)

        self._after_write(normalized)
        self._emit("settings_changed", None)
        return PatchOutcome(applied=list(normalized), rejected=[])

    def _restore(self, previous: Mapping[str, str]) -> None:
        for key, value in previous.items():
            try:
                self._deps.store.set_setting(key, value)
            except Exception:  # noqa: BLE001 - 回滚尽力而为，失败留给日志/上层
                pass

    # ── 副作用 ────────────────────────────────────────────────────
    def _after_write(self, normalized: Mapping[str, str]) -> None:
        changed = set(normalized)

        if "cache_size_limit_mb" in changed:
            self._apply_cache_limit(int(normalized["cache_size_limit_mb"]))

        plan_keys = sorted(changed & PLAYBACK_PLAN_KEYS)
        if plan_keys:
            self._apply_driver_change(normalized)
            self._publish_plan_invalidated(plan_keys)
            try:
                self._invalidate("settings:" + ",".join(plan_keys))
            except Exception:  # noqa: BLE001 - 计划重建失败不该回滚已保存的设置
                pass

        if changed & (LLM_KEYS | set(SECRET_KEYS)):
            self._refresh_analysis_service()

    def _apply_cache_limit(self, limit_mb: int) -> None:
        cache = self._deps.cache_manager
        if cache is None:
            return
        cache.max_size_mb = limit_mb
        try:
            cache.enforce_size_limit()
        except OSError:
            pass  # 只读/权限异常不能让保存失败

    def _apply_driver_change(self, normalized: Mapping[str, str]) -> None:
        deps = self._deps
        if "tts_driver" not in normalized or deps.driver_manager is None:
            return
        driver = deps.driver_manager.get_driver(normalized["tts_driver"])
        if driver is None:
            return
        deps.current_driver_id = driver.id
        session = deps.playback
        if session is not None:
            session.configure(deps.cache_manager, deps.driver_manager, driver.id)
            session.stop()

    def _publish_plan_invalidated(self, keys: list[str]) -> None:
        reason = "driver_changed" if "tts_driver" in keys else "narrator_changed"
        self._emit(
            "playback_plan_invalidated", {"reason": reason, "keys": keys}
        )

    def _refresh_analysis_service(self) -> None:
        """LLM/TTS 配置变化后重建分析服务：在跑的任务各自持旧实例，只影响新任务。"""
        deps = self._deps
        store = deps.store
        try:
            from services.analysis_service import AnalysisService
            from storage.repository import AnalysisRepository

            repo = AnalysisRepository(store.db_path)
            service = AnalysisService.build(store, repo, store.get_all_settings())
        except Exception:  # noqa: BLE001 - 重建失败不应回滚已保存的设置
            return
        previous_repo = deps.analysis_repo
        deps.analysis_repo = repo
        deps.analysis_service = service
        if previous_repo is not None and previous_repo is not repo:
            try:
                previous_repo.close()
            except Exception:  # noqa: BLE001
                pass
