# -*- coding: utf-8 -*-
"""Studio M2：LLM 标注（labeler.py）单测与人工保护（S-12）。"""
from __future__ import annotations

import json

import pytest

from studio.errors import StudioError, StudioProviderError
from tests.fixtures.studio import close_studio, make_studio

SCRIPT = "李明走了进来。\n\n“你好，我是李明。”\n\n“明哥你好。”\n\n“王芳来了。”"


class FakeLLM:
    def __init__(self, responder=None):
        self.calls: list[dict] = []
        self.responder = responder

    def __call__(self, messages, system_prompt="", timeout_sec=120.0):
        payload = json.loads(messages[0]["content"])
        self.calls.append(
            {
                "payload": payload,
                "system_prompt": system_prompt,
                "messages": messages,
                "timeout_sec": timeout_sec,
            }
        )
        if self.responder is not None:
            return self.responder(payload, len(self.calls))
        result = []
        for item in payload["lines"]:
            text = item["text"]
            if "李明走了进来" in text:
                result.append(
                    {"id": item["id"], "role": "旁白", "emotion": ["平静"], "confidence": 0.9}
                )
            elif "你好，我是李明" in text:
                result.append(
                    {"id": item["id"], "role": "李明", "emotion": ["开心"], "confidence": 0.8}
                )
            elif "明哥你好" in text:
                result.append(
                    {
                        "id": item["id"],
                        "role": "明哥",
                        "emotion": ["悲伤", "悲伤"],
                        "confidence": 0.7,
                    }
                )
            else:
                result.append(
                    {
                        "id": item["id"],
                        "role": "王芳",
                        "emotion": [
                            "超长情绪标签字符超过十六个字符长度",
                            "愤怒",
                            "开心",
                            "悲伤",
                        ],
                        "confidence": 0.6,
                    }
                )
        return result


def _env(tmp_path, responder=None):
    fake = FakeLLM(responder)
    service, store, character_store = make_studio(
        tmp_path, llm_caller_factory=lambda settings: fake
    )
    return service, store, character_store, fake


def _project(service):
    detail = service.create_project(
        "标注测试",
        SCRIPT,
    )
    pid = detail["id"]
    liming = service.create_role(
        pid, name="李明", alias="明哥", voice_mode="preset", voice_id="苏打"
    )
    return detail, liming


def test_label_project_updates_role_and_emotion_with_protection(tmp_path):
    service, _store, character_store, fake = _env(tmp_path)
    try:
        detail, liming = _project(service)
        pid = detail["id"]
        narrator_id = detail["narratorRoleId"]
        lines = detail["lines"]
        l0, l1, l2, l3 = lines
        assert l3["kind"] == "dialogue"

        # 锁定一句；另一句人工指定角色（role_source=manual）
        service.patch_line(l2["id"], {"locked": True})
        manual = service.patch_line(l1["id"], {"roleId": narrator_id})
        assert manual["roleSource"] == "manual"

        # 先渲染第 0 句（应被标注改动标 stale）
        rendered = service.render_line(l0["id"])
        assert rendered["status"] == "ok"

        result = service.label_project(pid)
        assert result["updated"] == 3
        assert result["skippedLocked"] == 1
        assert result["failed"] == []
        assert len(result["createdRoles"]) == 1
        created = result["createdRoles"][0]
        assert created["name"] == "王芳"
        assert created["source"] == "llm"
        assert created["voiceMode"] == "preset" and created["voiceId"] == "冰糖"

        after = {line["id"]: line for line in service.get_project(pid)["lines"]}
        # 旁白行：角色不变（旁白），情绪更新 → 已生成音频变 stale
        assert after[l0["id"]]["roleId"] == narrator_id
        assert after[l0["id"]]["roleSource"] == "rule"
        assert after[l0["id"]]["params"]["emotion"]["tags"] == ["平静"]
        assert after[l0["id"]]["status"] == "stale"
        # 人工指定角色的行：角色保持 manual，不被 LLM 覆盖；情绪仍更新
        assert after[l1["id"]]["roleId"] == narrator_id
        assert after[l1["id"]]["roleSource"] == "manual"
        assert after[l1["id"]]["params"]["emotion"]["tags"] == ["开心"]
        # 锁定行完全不动
        assert after[l2["id"]]["locked"] is True
        assert after[l2["id"]]["params"]["emotion"]["tags"] == []
        assert after[l2["id"]]["status"] == "pending"
        # 新角色：别名/情绪清洗（截断 16 字、去重、最多 3 个）
        assert after[l3["id"]]["roleId"] == created["id"]
        assert after[l3["id"]]["roleSource"] == "llm"
        tags = after[l3["id"]]["params"]["emotion"]["tags"]
        assert len(tags) == 3
        assert len(tags[0]) == 16 and tags[1:] == ["愤怒", "开心"]

        # LLM 只看到 3 句未锁定行，且携带角色表与词表；锁定行不在请求里
        assert len(fake.calls) == 1
        payload = fake.calls[0]["payload"]
        assert {item["id"] for item in payload["lines"]} == {
            l0["id"],
            l1["id"],
            l3["id"],
        }
        assert payload["roles"][1]["name"] == "李明"
        assert payload["roles"][1]["aliases"] == ["明哥"]
        assert "悲伤" in payload["emotionTags"]
        assert "JSON" in fake.calls[0]["system_prompt"]
        assert fake.calls[0]["timeout_sec"] == 120.0
        # 已存在角色保留别名映射；新建角色落库
        assert any(role["name"] == "李明" for role in service.get_project(pid)["roles"])
    finally:
        close_studio(service, character_store)


def test_label_parse_failure_writes_nothing(tmp_path):
    service, store, character_store, _fake = _env(tmp_path, responder=lambda payload, n: None)
    try:
        detail, _liming = _project(service)
        pid = detail["id"]
        roles_before = len(store.list_roles(pid))
        lines_before = service.get_project(pid)["lines"]
        with pytest.raises(StudioProviderError) as excinfo:
            service.label_project(pid)
        assert "无法解析" in excinfo.value.message
        assert len(store.list_roles(pid)) == roles_before
        assert service.get_project(pid)["lines"] == lines_before
    finally:
        close_studio(service, character_store)


def test_label_line_scope_unknown_ids_and_all_locked(tmp_path):
    service, _store, character_store, fake = _env(tmp_path)
    try:
        detail, _liming = _project(service)
        pid = detail["id"]
        l0, l1 = detail["lines"][0], detail["lines"][1]

        result = service.label_project(pid, ["missing"])
        assert result == {
            "updated": 0,
            "createdRoles": [],
            "failed": [{"lineId": "missing", "reason": "句子不存在或不属于当前项目"}],
            "skippedLocked": 0,
        }
        assert fake.calls == []

        scoped = service.label_project(pid, [l0["id"], "missing"])
        assert scoped["updated"] == 1
        assert scoped["failed"] == [
            {"lineId": "missing", "reason": "句子不存在或不属于当前项目"}
        ]
        assert len(fake.calls) == 1
        assert [item["id"] for item in fake.calls[0]["payload"]["lines"]] == [l0["id"]]

        for line in service.get_project(pid)["lines"]:
            service.patch_line(line["id"], {"locked": True})
        with pytest.raises(StudioError) as excinfo:
            service.label_project(pid)
        assert "锁定" in excinfo.value.message
    finally:
        close_studio(service, character_store)


def test_label_requires_cloud_llm_config(tmp_path):
    service, _store, character_store = make_studio(
        tmp_path,
        get_setting=lambda key, default="": (
            "cloud" if key == "llm_mode" else default
        ),
    )
    try:
        detail = service.create_project("未配置", "你好。")
        with pytest.raises(StudioError) as excinfo:
            service.label_project(detail["id"])
        assert "未配置云端 LLM" in excinfo.value.message
    finally:
        close_studio(service, character_store)


def test_label_caller_exception_is_provider_error(tmp_path):
    def boom(payload, n):
        raise RuntimeError("network down")

    service, _store, character_store, _fake = _env(tmp_path, responder=boom)
    try:
        detail, _liming = _project(service)
        with pytest.raises(StudioProviderError) as excinfo:
            service.label_project(detail["id"])
        assert "network down" in excinfo.value.message
    finally:
        close_studio(service, character_store)
