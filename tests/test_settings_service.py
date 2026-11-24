# -*- coding: utf-8 -*-
"""P3-05：设置服务（白名单、patch 语义、密钥三态、副作用与回滚）。

逐条对应本任务的完成条件：

- 普通保存不误清密钥 → ``test_patch_retains_untouched_secret``；
- GET 不返回明文 → ``test_get_never_echoes_plaintext``；
- 无效配置不部分保存 → ``test_invalid_patch_writes_nothing`` / ``test_unknown_key_rejected``；
- 凭据与 SQLite 不能跨系统原子时明确报告并回滚 → ``test_secret_failure_rolls_back_and_reports``；
- 缓存上限即时应用 → ``test_cache_limit_applied_immediately``；
- 驱动/旁白变化发布计划失效意图 → ``test_playback_keys_publish_plan_invalidation``；
- LLM 配置只影响新任务 → ``test_llm_change_rebuilds_service_for_next_task``。
"""
from __future__ import annotations

import pytest

from services.settings_service import (
    PLAYBACK_PLAN_KEYS,
    SettingsService,
    SettingsValidationError,
    allowed_keys,
    normalize_patch,
)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    """tmp store + deps + 记录事件的服务实例。"""
    from src.server.deps import init_deps, reset_deps

    reset_deps()
    deps = init_deps(
        db_path=str(tmp_path / "store.db"), cache_dir=str(tmp_path / "cache")
    )
    events: list[tuple[str, object]] = []

    def emit(event, data=None):
        events.append((event, data))

    service = SettingsService(deps, emit=emit)
    yield service, deps, events
    reset_deps()


# ── 白名单与 patch 语义 ─────────────────────────────────────────────
def test_allowed_keys_are_documented():
    keys = set(allowed_keys())
    # 代码里真实读写的键 + 两个密钥必须都在白名单里
    for required in (
        "tts_driver",
        "narrator_voice",
        "narrator_voice_params",
        "cache_size_limit_mb",
        "default_speed",
        "llm_mode",
        "llm_endpoint",
        "llm_model",
        "llm_api_key",
        "mimo_api_key",
    ):
        assert required in keys


def test_unknown_key_rejected(ctx):
    service, deps, _events = ctx
    with pytest.raises(SettingsValidationError) as excinfo:
        service.apply({"bogus_key": "1"})
    assert "bogus_key" in excinfo.value.errors
    assert deps.store.get_setting("bogus_key", "") == ""


def test_invalid_patch_writes_nothing(ctx):
    service, deps, _events = ctx
    before = deps.store.get_setting("llm_mode", "")
    with pytest.raises(SettingsValidationError) as excinfo:
        service.apply({"llm_mode": "cloud", "default_speed": "9.0"})
    assert set(excinfo.value.errors) == {"default_speed"}
    assert deps.store.get_setting("llm_mode", "") == before, "校验失败不能部分写入"
    assert deps.store.get_setting("default_speed", "") != "9.0"


def test_patch_only_writes_given_keys(ctx):
    service, deps, _events = ctx
    service.apply({"llm_model": "model-a", "cache_size_limit_mb": "512"})
    service.apply({"llm_model": "model-b"})
    assert deps.store.get_setting("llm_model", "") == "model-b"
    assert deps.store.get_setting("cache_size_limit_mb", "") == "512"


def test_driver_key_must_be_registered(ctx):
    service, _deps, _events = ctx
    with pytest.raises(SettingsValidationError) as excinfo:
        service.apply({"tts_driver": "no-such-driver"})
    assert "tts_driver" in excinfo.value.errors
    assert normalize_patch({"tts_driver": "edge-tts"}, {"edge-tts"}) == {
        "tts_driver": "edge-tts"
    }


# ── 密钥三态 ────────────────────────────────────────────────────────
def test_get_never_echoes_plaintext(ctx):
    service, _deps, _events = ctx
    service.apply({"llm_api_key": "sk-secret-1"})
    masked = service.masked()
    assert masked["llm_api_key"] == ""
    assert masked["has_llm_api_key"] is True
    assert "sk-secret-1" not in str(masked)


def test_patch_retains_untouched_secret(ctx):
    service, _deps, _events = ctx
    service.apply({"llm_api_key": "sk-secret-1"})
    service.apply({"llm_mode": "cloud"})  # 不带密钥键 = retain
    assert service.masked()["has_llm_api_key"] is True
    service.apply({"llm_api_key": ""})    # 空串 = clear
    assert service.masked()["has_llm_api_key"] is False


def test_secret_failure_rolls_back_and_reports(ctx, monkeypatch):
    service, deps, events = ctx
    service.apply({"llm_model": "before"})
    events.clear()

    import character_engine.character_store as store_mod

    def boom(_key, _value):
        raise RuntimeError("keyring down")

    monkeypatch.setattr(store_mod, "set_secret", boom)
    outcome = service.apply({"llm_model": "after", "llm_api_key": "sk-new"})

    assert outcome.applied == [], "凭据失败时不能声称已应用"
    assert [item["key"] for item in outcome.rejected] == ["llm_api_key"]
    assert outcome.rejected[0]["code"] == "provider_unavailable"
    assert deps.store.get_setting("llm_model", "") == "before", "可恢复项必须回滚"
    assert events == [], "失败时不应广播 settings_changed"


# ── 副作用 ──────────────────────────────────────────────────────────
def test_cache_limit_applied_immediately(ctx):
    service, deps, _events = ctx
    service.apply({"cache_size_limit_mb": "256"})
    assert deps.cache_manager.max_size_mb == 256


def test_playback_keys_publish_plan_invalidation(ctx):
    service, _deps, events = ctx
    service.apply({"narrator_voice": "zh-CN-YunxiNeural"})
    names = [name for name, _data in events]
    assert "settings_changed" in names
    invalidation = [data for name, data in events if name == "playback_plan_invalidated"]
    assert invalidation, "旁白音色变化必须发布播放计划失效意图"
    assert invalidation[0]["keys"] == sorted({"narrator_voice"})
    assert set(PLAYBACK_PLAN_KEYS) >= {"narrator_voice", "tts_driver"}


def test_speed_change_does_not_invalidate_plan(ctx):
    service, _deps, events = ctx
    service.apply({"default_speed": "1.25"})
    assert not [name for name, _ in events if name == "playback_plan_invalidated"]


def test_llm_change_rebuilds_service_for_next_task(ctx):
    service, deps, _events = ctx
    previous = deps.analysis_service
    service.apply({"llm_model": "another-model"})
    assert deps.analysis_service is not previous, "新任务应使用新配置构建的服务"
    assert previous is not None, "在跑的任务仍持有旧实例（只影响新任务）"


def test_text_setting_clear(ctx):
    service, deps, _events = ctx
    service.apply({"llm_endpoint": "https://api.example.com/v1/chat/completions"})
    assert deps.store.get_setting("llm_endpoint", "").startswith("https://")
    service.apply({"llm_endpoint": ""})
    assert deps.store.get_setting("llm_endpoint", "") == ""
