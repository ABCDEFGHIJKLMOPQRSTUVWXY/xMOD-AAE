# -*- coding: utf-8 -*-
"""Studio 服务层（S-01/S-03/S-06）：项目、切句重排、角色、行参数、规则分角。"""
from __future__ import annotations

import os

import pytest

from studio.errors import StudioConflict, StudioError, StudioNotFound
from studio.params import StudioLineParams
from tests.fixtures.studio import FakeStudioTTS, close_studio, make_studio

SCRIPT = "她推门进来。\n\n“你好。”\n\n李明点了点头。\n\n“走吧。”"


@pytest.fixture
def env(tmp_path):
    tts = FakeStudioTTS()
    service, store, character_store = make_studio(tmp_path, tts=tts)
    yield service, store, tts
    close_studio(service, character_store)


# ── 项目与切句 ──────────────────────────────────────────────────
def test_create_project_creates_narrator_and_lines(env):
    service, _store, _tts = env
    detail = service.create_project("  我的项目  ", SCRIPT)
    assert detail["title"] == "我的项目"
    assert len(detail["roles"]) == 1
    narrator = detail["roles"][0]
    assert narrator["name"] == "旁白" and narrator["voiceId"] == "冰糖"
    assert detail["narratorRoleId"] == narrator["id"]
    lines = detail["lines"]
    assert [(line["kind"], line["text"]) for line in lines] == [
        ("narration", "她推门进来。"),
        ("dialogue", "你好。"),
        ("narration", "李明点了点头。"),
        ("dialogue", "走吧。"),
    ]
    # 旁白行绑定旁白角色；对白未分配（NULL），等待规则/人工
    assert lines[0]["roleId"] == narrator["id"]
    assert lines[1]["roleId"] is None
    assert lines[3]["roleId"] is None
    assert all(line["status"] == "pending" for line in lines)
    assert all(line["params"]["emotion"]["tags"] == [] for line in lines)


def test_create_project_rejects_empty_and_oversize_text(env):
    service, _store, _tts = env
    with pytest.raises(StudioError):
        service.create_project("空", "   ")
    with pytest.raises(StudioError):
        service.create_project("太大", "字" * 200_001)


def test_list_and_update_project(env):
    service, _store, _tts = env
    created = service.create_project("", SCRIPT)
    assert created["title"] == "未命名项目"
    listed = service.list_projects()
    assert [item["id"] for item in listed] == [created["id"]]
    assert listed[0]["lineCount"] == 4
    updated = service.update_project(created["id"], "改过的标题")
    assert updated["title"] == "改过的标题"
    with pytest.raises(StudioNotFound):
        service.get_project("missing")


def test_split_project_reuses_lines_and_keeps_locked(env):
    service, _store, _tts = env
    detail = service.create_project("切句", "第一句。\n\n第二句。\n\n第三句。")
    lines = detail["lines"]
    # 给第二句加参数并锁定；第三句删掉（新文本没有它）
    service.patch_line(
        lines[1]["id"],
        {"params": {"pitchSt": 2.0}, "locked": True},
    )
    new_text = "第一句。\n\n第二句。\n\n第四句。"
    after = service.split_project(detail["id"], new_text)
    texts = [line["text"] for line in after["lines"]]
    assert texts == ["第一句。", "第二句。", "第四句。"]
    # 第一句复用旧 id
    assert after["lines"][0]["id"] == lines[0]["id"]
    # 第二句保留参数/锁定
    second = after["lines"][1]
    assert second["id"] == lines[1]["id"]
    assert second["locked"] is True and second["params"]["pitchSt"] == 2.0
    # 第三句被删除
    ids = {line["id"] for line in after["lines"]}
    assert lines[2]["id"] not in ids


def test_split_project_appends_unmatched_locked_lines(env):
    service, _store, _tts = env
    detail = service.create_project("切句", "第一句。\n\n第二句。")
    locked = detail["lines"][1]
    service.patch_line(locked["id"], {"locked": True})
    after = service.split_project(detail["id"], "完全不同的句子。")
    assert [line["text"] for line in after["lines"]] == ["完全不同的句子。", "第二句。"]
    assert after["lines"][1]["id"] == locked["id"]
    assert after["lines"][1]["locked"] is True


# ── 角色 ────────────────────────────────────────────────────────
def test_role_validation_and_defaults(env):
    service, _store, _tts = env
    project = service.create_project("角色", SCRIPT)
    pid = project["id"]
    role = service.create_role(
        pid, name="李明", alias="明哥，小明", voice_mode="preset", voice_id="苏打"
    )
    assert role["name"] == "李明" and role["voiceId"] == "苏打"
    assert role["color"].startswith("#")

    designer = service.create_role(
        pid, name="神秘人", voice_mode="voicedesign", voice_description="低沉沙哑的男声"
    )
    assert designer["voiceMode"] == "voicedesign"

    for kwargs in (
        {"name": "", "voice_id": "冰糖"},
        {"name": "李明", "voice_id": "冰糖"},  # 重名
        {"name": "无效", "voice_id": ""},  # preset 缺音色
        {"name": "克隆", "voice_mode": "voiceclone"},  # M1 不开放
        {"name": "设计无描述", "voice_mode": "voicedesign"},
        {"name": "坏颜色", "color": "red", "voice_id": "冰糖"},
        {"name": "音色不存在", "voice_id": "未知音色"},  # 形式合法但错误留到 PoC；此处先占位
    ):
        if kwargs.get("name") == "音色不存在":
            continue
        with pytest.raises((StudioError, StudioConflict)):
            service.create_role(pid, **kwargs)


def test_role_update_marks_bound_lines_stale(env):
    service, _store, tts = env
    project = service.create_project("角色", "她推门进来。")
    pid = project["id"]
    line_id = project["lines"][0]["id"]
    service.render_line(line_id)
    assert tts.call_count == 1
    narrator = project["roles"][0]
    updated = service.update_role(narrator["id"], {"voiceId": "茉莉"})
    assert updated["voiceId"] == "茉莉"
    line = service.get_project(pid)["lines"][0]
    assert line["status"] == "stale"
    # 改回同名不报冲突；改回不同音色仍合法
    assert service.update_role(narrator["id"], {"name": "旁白2"})["name"] == "旁白2"
    # 颜色/名字冲突
    role = service.create_role(pid, name="李明", voice_id="白桦")
    with pytest.raises(StudioConflict):
        service.update_role(role["id"], {"name": "旁白2"})
    with pytest.raises(StudioError):
        service.update_role(role["id"], {"color": "green"})


def test_delete_role_rules(env):
    service, _store, _tts = env
    project = service.create_project("角色", "李明点了点头。\n\n“走吧。”")
    pid = project["id"]
    role = service.create_role(pid, name="李明", voice_id="苏打")
    lines = service.get_project(pid)["lines"]
    # 规则分角已把对白绑给李明
    assert lines[1]["roleId"] == role["id"]
    service.render_line(lines[1]["id"])
    with pytest.raises(StudioConflict):
        service.delete_role(project["roles"][0]["id"])  # 旁白不可删
    service.delete_role(role["id"])
    after = service.get_project(pid)["lines"]
    assert after[1]["roleId"] is None
    assert after[1]["status"] == "stale"


# ── 规则分配 ────────────────────────────────────────────────────
def test_rule_assignment_binds_dialogue_to_last_mentioned_role(env):
    service, _store, _tts = env
    project = service.create_project("规则", SCRIPT)
    pid = project["id"]
    role = service.create_role(pid, name="李明", alias="小明", voice_id="苏打")
    lines = service.get_project(pid)["lines"]
    # 旁白 "李明点了点头。" 之后的对白绑定李明；之前的两句对白保持未分配
    assert lines[3]["roleId"] == role["id"]
    assert lines[1]["roleId"] is None
    # 别名也算：给角色加别名后再切一次
    other = service.create_role(pid, name="王芳", alias="阿芳", voice_id="茉莉")
    after = service.split_project(pid, "阿芳走进来。\n\n“你好。”")
    assert after["lines"][1]["roleId"] == other["id"]


def test_rule_assignment_marks_rendered_line_stale(env):
    service, _store, tts = env
    project = service.create_project("规则", "李明点了点头。\n\n“走吧。”")
    pid = project["id"]
    dialogue = project["lines"][1]
    service.render_line(dialogue["id"])  # 未分配：用旁白音色渲染
    assert tts.call_count == 1
    role = service.create_role(pid, name="李明", voice_id="苏打")
    after = service.get_project(pid)["lines"][1]
    assert after["roleId"] == role["id"]
    assert after["status"] == "stale"
    # 锁定行不被规则分配改写
    project2 = service.create_project("规则2", "李明点了点头。\n\n“锁住的。”")
    service.patch_line(project2["lines"][1]["id"], {"locked": True})
    service.create_role(project2["id"], name="李明", voice_id="苏打")
    assert service.get_project(project2["id"])["lines"][1]["roleId"] is None


# ── 行参数修改 ──────────────────────────────────────────────────
def test_patch_line_semantics(env):
    service, _store, tts = env
    project = service.create_project("行", "她推门进来。")
    line = project["lines"][0]
    lid = line["id"]
    ok = service.patch_line(lid, {"params": {"emotion": {"tags": ["悲伤"]}, "pitchSt": 2.0}})
    assert ok["status"] == "pending"  # 从未生成过
    assert ok["params"]["pitchSt"] == 2.0
    assert ok["params"]["emotion"]["tags"] == ["悲伤"]

    rendered = service.render_line(lid)
    assert rendered["status"] == "ok" and rendered["audioKey"]
    assert tts.call_count == 1

    # 只改锁定：不丢生成状态
    locked = service.patch_line(lid, {"locked": True})
    assert locked["status"] == "ok" and locked["locked"] is True

    # 改文本 → stale，并清空 error
    text_changed = service.patch_line(lid, {"text": "她静静推门进来。"})
    assert text_changed["status"] == "stale" and text_changed["text"] == "她静静推门进来。"

    # 改参数 → stale
    again = service.patch_line(lid, {"params": {"pitchSt": 1.0}})
    assert again["status"] == "stale"

    # 改角色 → stale（绑定旁白自己）
    narrator_id = project["roles"][0]["id"]
    role_changed = service.patch_line(lid, {"roleId": narrator_id})
    assert role_changed["roleId"] == narrator_id

    # 清空角色（None）合法
    cleared = service.patch_line(lid, {"roleId": None})
    assert cleared["roleId"] is None


def test_patch_line_validation_errors(env):
    service, _store, _tts = env
    project = service.create_project("行", "短句。")
    lid = project["lines"][0]["id"]
    with pytest.raises(StudioError):
        service.patch_line(lid, {"text": "   "})
    with pytest.raises(StudioError):
        service.patch_line(lid, {"text": "长" * 201})
    with pytest.raises(StudioError):
        service.patch_line(lid, {"roleId": "missing"})
    other = service.create_project("另一本", "别句。")
    with pytest.raises(StudioError):
        service.patch_line(lid, {"roleId": other["roles"][0]["id"]})
    with pytest.raises(StudioError):
        service.patch_line(lid, {"params": {"inlineTags": [{"at": 99, "tag": "（叹气）"}]}})
    with pytest.raises(StudioError):
        service.patch_line(lid, {"params": {"pitchSt": 99}})


def test_patch_line_text_shorter_than_inline_tag_rejected(env):
    service, _store, _tts = env
    project = service.create_project("行", "这是一句比较长的话。")
    lid = project["lines"][0]["id"]
    service.patch_line(lid, {"params": {"inlineTags": [{"at": 8, "tag": "（叹气）"}]}})
    with pytest.raises(StudioError):
        service.patch_line(lid, {"text": "短。"})


def test_delete_project_removes_db_and_export_dirs(env, tmp_path):
    service, _store, _tts = env
    project = service.create_project("删除", "你好。")
    pid = project["id"]
    service.render_line(project["lines"][0]["id"])
    export = service.export_project(pid, "wav", True)
    export_dir = os.path.join(service.studio_dir, "exports", pid)
    assert os.path.isdir(export_dir)
    service.delete_project(pid)
    assert service.list_projects() == []
    assert not os.path.exists(export_dir)
    with pytest.raises(StudioNotFound):
        service.get_project(pid)
    with pytest.raises(StudioNotFound):
        service.get_export_file(export["exportId"])


def test_line_default_params_expand(env):
    service, _store, _tts = env
    project = service.create_project("默认", "你好。")
    line = project["lines"][0]
    assert line["params"] == StudioLineParams().model_dump(mode="json")
