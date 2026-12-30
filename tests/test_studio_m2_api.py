# -*- coding: utf-8 -*-
"""Studio M2 API：标注 / 样本流程 / 任务取消 / SRT / 缓存清理 / 来源字段。"""
from __future__ import annotations

import base64
import time

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import ServerConfig
from server.deps import get_studio_service, reset_deps
from tests.fixtures.doubles import wav_bytes
from tests.fixtures.studio import FakeStudioTTS


class SlowTTS(FakeStudioTTS):
    def __init__(self, delay: float = 0.12):
        super().__init__()
        self.delay = delay

    def synthesize(self, **kwargs):
        time.sleep(self.delay)
        return super().synthesize(**kwargs)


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
        service.samples.tts_client = fake
        yield client, service, fake
    reset_deps()


def _wait_job(client, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/studio/jobs/{job_id}").json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.02)
    raise AssertionError("任务未在超时内完成")


def _project(client, text: str = "你好。\n\n“再见。”") -> dict:
    response = client.post(
        "/api/studio/projects", json={"title": "M2 项目", "text": text}
    )
    assert response.status_code == 200, response.text
    return response.json()


# ── 来源字段与人工保护 ─────────────────────────────────────────
def test_role_and_line_source_fields(api):
    client, _service, _fake = api
    project = _project(client)
    pid = project["id"]
    narrator = project["roles"][0]
    assert narrator["source"] == "user"
    narration = project["lines"][0]
    assert narration["roleSource"] == "rule"
    assert project["lines"][1]["roleSource"] == ""

    patched = client.patch(
        f"/api/studio/lines/{project['lines'][1]['id']}",
        json={"roleId": narrator["id"]},
    )
    assert patched.status_code == 200
    assert patched.json()["roleSource"] == "manual"
    cleared = client.patch(
        f"/api/studio/lines/{project['lines'][1]['id']}",
        json={"roleId": None},
    )
    assert cleared.json()["roleSource"] == ""

    # 角色改成 voiceclone 需要先固化样本
    bad_clone = client.patch(
        f"/api/studio/roles/{narrator['id']}", json={"voiceMode": "voiceclone"}
    )
    assert bad_clone.status_code == 400
    assert bad_clone.json()["code"] == "invalid_request"


# ── LLM 标注 ───────────────────────────────────────────────────
def test_label_endpoint_and_provider_failure(api):
    client, service, _fake = api
    project = _project(client)
    pid = project["id"]
    line_id = project["lines"][1]["id"]
    role = client.post(
        f"/api/studio/projects/{pid}/roles",
        json={"name": "李明", "alias": "明哥", "voiceMode": "preset", "voiceId": "苏打"},
    ).json()

    calls = []

    def fake_caller(messages, system_prompt="", timeout_sec=120.0):
        payload = __import__("json").loads(messages[0]["content"])
        calls.append(payload)
        return [
            {
                "id": item["id"],
                "role": "李明" if "再见" in item["text"] else "旁白",
                "emotion": ["悲伤"],
                "confidence": 0.7,
            }
            for item in payload["lines"]
        ]

    service.labeler._caller_factory = lambda settings: fake_caller
    service.labeler._caller = None
    response = client.post(f"/api/studio/projects/{pid}/label", json={})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["updated"] >= 1
    assert result["failed"] == []
    detail = client.get(f"/api/studio/projects/{pid}").json()
    dialogue = next(line for line in detail["lines"] if line["id"] == line_id)
    assert dialogue["roleId"] == role["id"]
    assert dialogue["roleSource"] == "llm"
    assert dialogue["params"]["emotion"]["tags"] == ["悲伤"]
    assert len(calls) == 1

    # LLM 返回不可解析 → 502 且不写入
    service.labeler._caller_factory = lambda settings: (
        lambda messages, system_prompt="", timeout_sec=120.0: None
    )
    service.labeler._caller = None
    before = client.get(f"/api/studio/projects/{pid}").json()
    failure = client.post(f"/api/studio/projects/{pid}/label", json={})
    assert failure.status_code == 502
    assert failure.json()["code"] == "provider_unavailable"
    assert client.get(f"/api/studio/projects/{pid}").json() == before


# ── 角色样本流程 ───────────────────────────────────────────────
def test_sample_endpoints_design_upload_select_and_render(api):
    client, _service, fake = api
    project = _project(client)
    pid = project["id"]
    role_resp = client.post(
        f"/api/studio/projects/{pid}/roles",
        json={
            "name": "设计者",
            "voiceMode": "voicedesign",
            "voiceDescription": "清亮活泼的女声",
        },
    )
    assert role_resp.status_code == 200
    role = role_resp.json()

    generated = client.post(
        f"/api/studio/roles/{role['id']}/design-samples",
        json={"count": 2, "text": "试音文本。"},
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["roleId"] == role["id"]
    assert len(body["samples"]) == 2
    sample_id = body["samples"][0]["sampleId"]
    audio = client.get(body["samples"][0]["audioUrl"])
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"

    # 上传 5 秒 WAV
    raw = wav_bytes(seconds=5.0, sample_rate=24000)
    uploaded = client.post(
        f"/api/studio/roles/{role['id']}/upload-sample",
        json={"dataBase64": base64.b64encode(raw).decode(), "filename": "v.wav"},
    )
    assert uploaded.status_code == 200, uploaded.text
    upload_sample = uploaded.json()
    assert upload_sample["durationMs"] == 5000
    assert client.get(upload_sample["audioUrl"]).status_code == 200

    # 选样固化 → voiceclone，候选被删除
    selected = client.post(
        f"/api/studio/roles/{role['id']}/select-sample",
        json={"sampleId": sample_id},
    )
    assert selected.status_code == 200, selected.text
    selected_role = selected.json()
    assert selected_role["voiceMode"] == "voiceclone"
    assert selected_role["voiceId"] == role["id"]
    assert client.get(f"/api/studio/samples/{sample_id}/audio").status_code == 404

    # 绑定该角色后渲染：voiceclone 使用样本 data URI
    line_id = project["lines"][1]["id"]
    client.patch(f"/api/studio/lines/{line_id}", json={"roleId": role["id"]})
    rendered = client.post(f"/api/studio/lines/{line_id}/render", json={})
    assert rendered.status_code == 200, rendered.text
    assert rendered.json()["status"] == "ok"
    assert fake.calls[-1]["model"] == "mimo-v2.5-tts-voiceclone"
    assert fake.calls[-1]["voice"].startswith("data:audio/wav;base64,")

    # 错误路径
    assert (
        client.post(
            f"/api/studio/roles/{role['id']}/select-sample",
            json={"sampleId": "missing"},
        ).status_code
        == 404
    )
    bad_upload = client.post(
        f"/api/studio/roles/{role['id']}/upload-sample",
        json={"dataBase64": "!!!not-base64!!!"},
    )
    assert bad_upload.status_code == 400
    assert bad_upload.json()["code"] == "invalid_request"
    bad_count = client.post(
        f"/api/studio/roles/{role['id']}/design-samples", json={"count": 9}
    )
    assert bad_count.status_code in (400, 422)


# ── 导出 SRT / 缓存清理 ─────────────────────────────────────────
def test_export_srt_and_cache_clear(api):
    client, _service, _fake = api
    project = _project(client, "第一句。\n\n第二句。")
    pid = project["id"]
    line_id = project["lines"][0]["id"]
    rendered = client.post(f"/api/studio/lines/{line_id}/render", json={})
    assert rendered.status_code == 200
    assert client.get(f"/api/studio/lines/{line_id}/audio").status_code == 200

    exported = client.post(
        f"/api/studio/projects/{pid}/export", json={"format": "wav", "autoRender": True}
    )
    assert exported.status_code == 200, exported.text
    export = exported.json()
    assert export["srtUrl"] == f"/api/studio/exports/{export['exportId']}/srt"
    srt = client.get(export["srtUrl"])
    assert srt.status_code == 200
    assert srt.headers["content-type"].startswith("application/x-subrip")
    assert "attachment" in srt.headers["content-disposition"]
    text = srt.content.decode("utf-8")
    assert "1\n00:00:00,000 --> 00:00:00,200\n第一句。" in text
    assert "2\n00:00:00,200 --> 00:00:00,400\n第二句。" in text
    assert client.get("/api/studio/exports/missing/srt").status_code == 404

    cleared = client.delete("/api/studio/cache")
    assert cleared.status_code == 200
    body = cleared.json()
    assert body["removedFiles"] >= 1 and body["freedBytes"] > 0
    assert client.get(f"/api/studio/lines/{line_id}/audio").status_code == 404
    cleared_again = client.delete("/api/studio/cache").json()
    assert cleared_again == {"removedFiles": 0, "freedBytes": 0}


def test_export_auto_render_false_conflict(api):
    client, _service, _fake = api
    project = _project(client, "还没有生成的句子。")
    pid = project["id"]
    conflict = client.post(
        f"/api/studio/projects/{pid}/export", json={"format": "wav", "autoRender": False}
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "conflict"
    ok = client.post(
        f"/api/studio/projects/{pid}/export", json={"format": "wav", "autoRender": True}
    )
    assert ok.status_code == 200
    assert ok.json()["lineCount"] == 1


# ── 批量任务取消 ───────────────────────────────────────────────
def test_cancel_job_marks_cancelled(api):
    client, service, _fake = api
    slow = SlowTTS(0.12)
    service.tts_client = slow
    service.renderer.tts_client = slow
    service.samples.tts_client = slow
    project = _project(client, "一。\n\n二。\n\n三。\n\n四。")
    pid = project["id"]
    started = client.post(f"/api/studio/projects/{pid}/render", json={"staleOnly": True})
    assert started.status_code == 200
    job_id = started.json()["jobId"]
    cancelled = client.delete(f"/api/studio/jobs/{job_id}")
    assert cancelled.status_code == 200
    job = _wait_job(client, job_id)
    assert job["status"] == "cancelled"
    assert job["done"] < job["total"]
    assert job["currentLineId"] == ""

    # 已完成/不存在的任务取消
    assert client.delete("/api/studio/jobs/missing").status_code == 404


def test_cancel_finished_job_is_noop(api):
    client, _service, _fake = api
    project = _project(client, "一。")
    pid = project["id"]
    accepted = client.post(f"/api/studio/projects/{pid}/render", json={}).json()
    job = _wait_job(client, accepted["jobId"])
    assert job["status"] == "done"
    again = client.delete(f"/api/studio/jobs/{accepted['jobId']}")
    assert again.status_code == 200
    assert again.json()["status"] == "done"
