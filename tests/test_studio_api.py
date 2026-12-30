# -*- coding: utf-8 -*-
"""Studio API 全链路（S-08）：端点、错误信封、鉴权、批处理与导出下载。"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import ServerConfig
from server.deps import get_studio_service, init_deps, reset_deps
from tests.fixtures.studio import FakeStudioTTS


@pytest.fixture
def api(tmp_path):
    reset_deps()
    fake = FakeStudioTTS()
    app = create_app(
        ServerConfig(port=0, token=""),
        db_path=str(tmp_path / "store.db"),
        cache_dir=str(tmp_path / "cache"),
    )
    with TestClient(app) as client:
        service = get_studio_service()
        service.tts_client = fake
        service.renderer.tts_client = fake
        yield client, service, fake
    reset_deps()


SCRIPT = "她推门进来。\n\n“你好。”\n\n李明点了点头。\n\n“走吧。”"


def _wait_job(client, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/studio/jobs/{job_id}").json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.02)
    raise AssertionError("任务未在超时内完成")


# ── 全链路 ──────────────────────────────────────────────────────
def test_studio_full_flow(api):
    client, service, fake = api

    created = client.post(
        "/api/studio/projects", json={"title": "API 项目", "text": SCRIPT}
    )
    assert created.status_code == 200, created.text
    project = created.json()
    pid = project["id"]
    assert project["title"] == "API 项目"
    assert len(project["roles"]) == 1 and project["roles"][0]["name"] == "旁白"
    narrator_id = project["narratorRoleId"]
    lines = project["lines"]
    assert [line["kind"] for line in lines] == [
        "narration",
        "dialogue",
        "narration",
        "dialogue",
    ]
    first_id = lines[0]["id"]

    # 列表 / 详情 / 改名
    listed = client.get("/api/studio/projects").json()["projects"]
    assert [item["id"] for item in listed] == [pid]
    assert listed[0]["lineCount"] == 4
    assert client.get(f"/api/studio/projects/{pid}").json()["id"] == pid
    patched_project = client.patch(f"/api/studio/projects/{pid}", json={"title": "改名"})
    assert patched_project.status_code == 200 and patched_project.json()["title"] == "改名"

    # 新建角色（规则把第 4 句对白绑到李明）
    role_resp = client.post(
        f"/api/studio/projects/{pid}/roles",
        json={"name": "李明", "alias": "明哥", "voiceMode": "preset", "voiceId": "苏打"},
    )
    assert role_resp.status_code == 200, role_resp.text
    role = role_resp.json()
    assert role["name"] == "李明" and role["voiceId"] == "苏打"
    detail = client.get(f"/api/studio/projects/{pid}").json()
    assert detail["lines"][3]["roleId"] == role["id"]

    # 行参数
    patch_resp = client.patch(
        f"/api/studio/lines/{first_id}",
        json={
            "params": {
                "emotion": {"tags": ["悲伤"], "intensity": 1.2, "text": ""},
                "pitchSt": 0.0,
            }
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    line = patch_resp.json()
    assert line["status"] == "pending"
    assert line["params"]["emotion"]["tags"] == ["悲伤"]
    assert line["params"]["rate"] == 1.0  # 默认值补齐
    assert line["params"]["rateMode"] == "atempo"

    # 渲染（命中第一句）→ takes → force 再渲染
    rendered = client.post(
        f"/api/studio/lines/{first_id}/render", json={"force": False}
    )
    assert rendered.status_code == 200, rendered.text
    line = rendered.json()
    assert line["status"] == "ok" and line["durationMs"] == 200
    assert line["audioUrl"] == f"/api/studio/lines/{first_id}/audio"
    first_key = line["audioKey"]
    assert fake.call_count == 1

    again = client.post(f"/api/studio/lines/{first_id}/render", json={})
    assert again.status_code == 200 and again.json()["audioKey"] == first_key
    assert fake.call_count == 1

    forced = client.post(f"/api/studio/lines/{first_id}/render", json={"force": True})
    assert forced.status_code == 200
    forced_line = forced.json()
    assert forced_line["audioKey"] != first_key
    assert fake.call_count == 2

    takes = client.get(f"/api/studio/lines/{first_id}/takes").json()["takes"]
    assert len(takes) == 2
    assert takes[0]["selected"] is True
    assert takes[0]["audioUrl"].startswith("/api/studio/takes/")

    # 取回旧 take
    old_take = next(take for take in takes if take["cacheKey"] == first_key)
    selected = client.post(
        f"/api/studio/lines/{first_id}/takes/{old_take['id']}/select"
    )
    assert selected.status_code == 200
    assert selected.json()["audioKey"] == first_key

    # 音频二进制端点
    audio_resp = client.get(f"/api/studio/lines/{first_id}/audio")
    assert audio_resp.status_code == 200
    assert audio_resp.headers["content-type"].startswith("audio/wav")
    assert audio_resp.content[:4] == b"RIFF"
    take_audio = client.get(old_take["audioUrl"])
    assert take_audio.status_code == 200 and take_audio.content[:4] == b"RIFF"

    # 角色改音色 → 绑定行 stale；旁白绑定第 1、2 句
    updated_role = client.patch(
        f"/api/studio/roles/{narrator_id}", json={"voiceId": "茉莉"}
    )
    assert updated_role.status_code == 200
    assert updated_role.json()["voiceId"] == "茉莉"
    detail = client.get(f"/api/studio/projects/{pid}").json()
    assert detail["lines"][0]["status"] == "stale"  # 已渲染 + 旁白换音色
    assert detail["lines"][2]["status"] == "pending"  # 从未渲染仍是 pending

    # 批量渲染（只跑未完成/过期且未锁定的行）
    job_resp = client.post(
        f"/api/studio/projects/{pid}/render", json={"staleOnly": True}
    )
    assert job_resp.status_code == 200, job_resp.text
    accepted = job_resp.json()
    job = _wait_job(client, accepted["jobId"])
    assert job["status"] == "done" and job["failed"] == 0
    assert job["done"] == job["total"] == 4
    assert job["currentLineId"] == ""
    assert job["errors"] == []

    # 导出 WAV（所有行已 ok → 不需要再调用 TTS）
    calls_before = fake.call_count
    export_resp = client.post(
        f"/api/studio/projects/{pid}/export", json={"format": "wav", "autoRender": True}
    )
    assert export_resp.status_code == 200, export_resp.text
    export = export_resp.json()
    assert export["format"] == "wav"
    assert export["lineCount"] == 4
    assert export["durationMs"] == 800
    assert export["timeline"]["lines"][0]["startMs"] == 0
    assert export["timeline"]["lines"][-1]["endMs"] == 800
    assert fake.call_count == calls_before

    download = client.get(export["downloadUrl"])
    assert download.status_code == 200
    assert download.content[:4] == b"RIFF"
    assert "attachment" in download.headers.get("content-disposition", "")

    # 查不到的下载
    assert client.get("/api/studio/exports/missing/download").status_code == 404

    # 重新切句：锁定行在末尾保留
    locked_id = detail["lines"][1]["id"]
    client.patch(f"/api/studio/lines/{locked_id}", json={"locked": True})
    split = client.post(
        f"/api/studio/projects/{pid}/split", json={"text": "全新的开头。"}
    )
    assert split.status_code == 200
    after = split.json()["lines"]
    assert [line["text"] for line in after] == ["全新的开头。", "你好。"]
    assert after[1]["id"] == locked_id

    # 删除角色 / 删除项目
    assert client.delete(f"/api/studio/roles/{role['id']}").status_code == 200
    assert client.delete(f"/api/studio/projects/{pid}").json() == {"ok": True}
    assert client.get(f"/api/studio/projects/{pid}").status_code == 404


# ── 错误信封与校验 ──────────────────────────────────────────────
def test_studio_error_envelopes(api):
    client, _service, fake = api
    missing = client.get("/api/studio/projects/nope")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    assert client.post("/api/studio/lines/nope/render", json={}).status_code == 404
    assert client.get("/api/studio/jobs/nope").status_code == 404
    assert client.get("/api/studio/lines/nope/audio").status_code == 404
    assert client.delete("/api/studio/projects/nope").status_code == 404

    bad_body = client.post("/api/studio/projects", json={"title": "x"})
    assert bad_body.status_code == 400
    assert bad_body.json()["code"] == "invalid_request"

    empty_text = client.post("/api/studio/projects", json={"title": "x", "text": "  "})
    assert empty_text.status_code == 400
    assert empty_text.json()["code"] == "invalid_request"

    project = client.post(
        "/api/studio/projects", json={"title": "校验", "text": "第一句。\n\n第二句。"}
    ).json()
    pid = project["id"]
    line_id = project["lines"][0]["id"]

    bad_param = client.patch(f"/api/studio/lines/{line_id}", json={"params": {"pitchSt": 99}})
    assert bad_param.status_code == 400
    assert bad_param.json()["code"] == "invalid_request"

    bad_tag_pos = client.patch(
        f"/api/studio/lines/{line_id}",
        json={"params": {"inlineTags": [{"at": 50, "tag": "（叹气）"}]}},
    )
    assert bad_tag_pos.status_code == 400

    bad_voice_mode = client.post(
        f"/api/studio/projects/{pid}/roles",
        json={"name": "克隆", "voiceMode": "voiceclone"},
    )
    assert bad_voice_mode.status_code in (400, 422)
    if bad_voice_mode.status_code == 400:
        assert bad_voice_mode.json()["code"] == "invalid_request"

    narrator_id = project["narratorRoleId"]
    delete_narrator = client.delete(f"/api/studio/roles/{narrator_id}")
    assert delete_narrator.status_code == 409
    assert delete_narrator.json()["code"] == "conflict"

    conflict_export = client.post(
        f"/api/studio/projects/{pid}/export", json={"format": "wav", "autoRender": False}
    )
    assert conflict_export.status_code == 409
    assert conflict_export.json()["code"] == "conflict"

    second_id = project["lines"][1]["id"]
    no_targets = client.post(
        f"/api/studio/projects/{pid}/render",
        json={"lineIds": [line_id], "force": False},
    )
    assert no_targets.status_code == 200
    job = _wait_job(client, no_targets.json()["jobId"])
    assert job["status"] == "done"
    job2_resp = client.post(
        f"/api/studio/projects/{pid}/render", json={"lineIds": [second_id]}
    )
    job2 = _wait_job(client, job2_resp.json()["jobId"])
    assert job2["status"] == "done"
    # 全部已生成后再要求只渲染未过期行 → 没有目标 → 409
    again = client.post(f"/api/studio/projects/{pid}/render", json={"staleOnly": True})
    assert again.status_code == 409
    assert fake.call_count == 2

    # 上游失败 → 502 契约错误
    fake.fail_times = 1
    client.patch(f"/api/studio/lines/{line_id}", json={"params": {"pitchSt": 1.0}})
    failed = client.post(f"/api/studio/lines/{line_id}/render", json={})
    assert failed.status_code == 502
    assert failed.json()["code"] == "provider_unavailable"


def test_studio_emotion_tags(api):
    client, _service, _fake = api
    body = client.get("/api/studio/emotion-tags").json()
    labels = [group["label"] for group in body["groups"]]
    assert labels == ["基础情绪", "复合情绪", "语调气质"]
    assert "悲伤" in body["groups"][0]["tags"]
    assert all(group["tags"] for group in body["groups"])


def test_studio_routes_require_token(tmp_path):
    reset_deps()
    try:
        app = create_app(
            ServerConfig(port=0, token="s3cret"),
            db_path=str(tmp_path / "store.db"),
            cache_dir=str(tmp_path / "cache"),
        )
        with TestClient(app) as client:
            assert client.get("/api/studio/projects").status_code == 401
            ok = client.get(
                "/api/studio/projects", headers={"X-Auth-Token": "s3cret"}
            )
            assert ok.status_code == 200
            assert ok.json() == {"projects": []}
            assert (
                client.get(
                    "/api/studio/emotion-tags", headers={"X-Auth-Token": "s3cret"}
                ).status_code
                == 200
            )
    finally:
        reset_deps()
