# -*- coding: utf-8 -*-
"""Studio 导出器（S-07）：拼接/静音/时间轴、自动渲染、格式与安全校验。"""
from __future__ import annotations

import os
import shutil
import wave

import pytest

from studio.errors import StudioConflict, StudioError, StudioNotFound
from tests.fixtures.doubles import wav_bytes
from tests.fixtures.studio import FakeStudioTTS, close_studio, make_studio

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="本机没有 ffmpeg"
)


def _make(tmp_path, wav: bytes | None = None):
    tts = FakeStudioTTS(wav=wav)
    service, store, character_store = make_studio(tmp_path, tts=tts)
    return service, store, character_store, tts


@pytest.fixture
def env(tmp_path):
    service, store, character_store, tts = _make(tmp_path)
    yield service, store, tts
    close_studio(service, character_store)


def _project(service):
    return service.create_project("导出", "第一句。\n\n“第二句。”")


def test_export_wav_concatenates_with_pauses_and_timeline(env):
    service, store, tts = env
    project = _project(service)
    pid = project["id"]
    first_id, second_id = (line["id"] for line in project["lines"])
    service.patch_line(first_id, {"params": {"pauseAfterMs": 100}})
    service.patch_line(second_id, {"params": {"pauseBeforeMs": 500}})
    service.render_line(first_id)
    service.render_line(second_id)
    assert tts.call_count == 2

    export = service.export_project(pid, "wav", auto_render=False)
    assert export["format"] == "wav"
    assert export["fileName"] == f"{export['exportId']}.wav"
    assert export["downloadUrl"] == f"/api/studio/exports/{export['exportId']}/download"
    assert export["lineCount"] == 2
    timeline = export["timeline"]
    assert timeline["durationMs"] == 1000
    assert timeline["lines"] == [
        {
            "lineId": first_id,
            "idx": 0,
            "roleId": project["narratorRoleId"],
            "roleName": "旁白",
            "kind": "narration",
            "text": "第一句。",
            "startMs": 0,
            "endMs": 200,
        },
        {
            "lineId": second_id,
            "idx": 1,
            "roleId": project["narratorRoleId"],
            "roleName": "旁白",
            "kind": "dialogue",
            "text": "第二句。",
            "startMs": 800,
            "endMs": 1000,
        },
    ]

    path, media_type, filename = service.get_export_file(export["exportId"])
    assert media_type == "audio/wav"
    assert filename == f"{export['exportId']}.wav"
    assert os.path.isfile(path)
    with wave.open(path, "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (
            1,
            2,
            24000,
        )
        assert reader.getnframes() == 24000
    row = store.get_export(export["exportId"])
    assert row is not None and row["project_id"] == pid
    assert row["path"].endswith(f"{export['exportId']}.wav")


def test_export_requires_finished_lines_unless_auto_render(env):
    service, _store, tts = env
    project = _project(service)
    pid = project["id"]
    with pytest.raises(StudioConflict) as excinfo:
        service.export_project(pid, "wav", auto_render=False)
    assert "尚未生成" in excinfo.value.message
    assert tts.call_count == 0

    export = service.export_project(pid, "wav", auto_render=True)
    assert export["lineCount"] == 2
    assert tts.call_count == 2
    lines = service.get_project(pid)["lines"]
    assert all(line["status"] == "ok" for line in lines)
    assert export["timeline"]["durationMs"] == 400


def test_export_auto_render_only_fills_missing_lines(env):
    service, _store, tts = env
    project = _project(service)
    pid = project["id"]
    first_id = project["lines"][0]["id"]
    service.render_line(first_id)  # 只先生成第一句
    assert tts.call_count == 1
    export = service.export_project(pid, "wav", auto_render=True)
    assert export["lineCount"] == 2
    assert tts.call_count == 2  # 仅第二句调用


def test_export_rejects_locked_stale_line_when_auto_rendering(env):
    service, _store, _tts = env
    project = _project(service)
    pid = project["id"]
    lid = project["lines"][0]["id"]
    service.render_line(lid)
    service.patch_line(lid, {"locked": True, "text": "改过的第一句。"})
    with pytest.raises(StudioConflict) as excinfo:
        service.export_project(pid, "wav", auto_render=True)
    assert "锁定" in excinfo.value.message


def test_export_empty_project_and_unknown_export(env):
    service, _store, _tts = env
    project = _project(service)
    pid = project["id"]
    for line in service.get_project(pid)["lines"]:
        service.store.delete_lines([line["id"]])
    with pytest.raises(StudioConflict) as excinfo:
        service.export_project(pid, "wav", auto_render=True)
    assert "没有可导出" in excinfo.value.message
    with pytest.raises(StudioNotFound):
        service.get_export_file("missing")
    with pytest.raises(StudioError):
        service.export_project(pid, "flac", auto_render=True)


def test_export_converts_nonstandard_line_audio(tmp_path):
    # 假 TTS 返回 16kHz 音频：渲染不转换，导出时由 ffmpeg 规整到 24kHz
    if shutil.which("ffmpeg") is None:
        pytest.skip("本机没有 ffmpeg")
    service, store, character_store, tts = _make(
        tmp_path, wav=wav_bytes(seconds=0.2, sample_rate=16000, freq=440.0)
    )
    try:
        project = _project(service)
        pid = project["id"]
        service.render_line(project["lines"][0]["id"])
        export = service.export_project(pid, "wav", auto_render=True)
        path, _media, _name = service.get_export_file(export["exportId"])
        with wave.open(path, "rb") as reader:
            assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (
                1,
                2,
                24000,
            )
        assert export["timeline"]["durationMs"] == pytest.approx(400, abs=10)
        assert tts.call_count == 2
    finally:
        close_studio(service, character_store)


@requires_ffmpeg
def test_export_mp3(tmp_path):
    service, store, character_store, tts = _make(tmp_path)
    try:
        project = _project(service)
        pid = project["id"]
        export = service.export_project(pid, "mp3", auto_render=True)
        assert export["format"] == "mp3"
        path, media_type, filename = service.get_export_file(export["exportId"])
        assert media_type == "audio/mpeg"
        assert filename.endswith(".mp3")
        assert os.path.getsize(path) > 0
        with open(path, "rb") as handle:
            head = handle.read(3)
        assert head != b"RIFF"
        assert tts.call_count == 2
    finally:
        close_studio(service, character_store)


def test_export_file_rejects_path_outside_exports(tmp_path):
    service, store, character_store, _tts = _make(tmp_path)
    try:
        project = _project(service)
        outside = tmp_path / "app-data" / "evil.wav"
        outside.parent.mkdir(parents=True, exist_ok=True)
        outside.write_bytes(wav_bytes())
        store.insert_export(
            {
                "id": "evil",
                "project_id": project["id"],
                "format": "wav",
                "path": "../evil.wav",
                "timeline_json": "{}",
            }
        )
        with pytest.raises(StudioNotFound):
            service.get_export_file("evil")
    finally:
        close_studio(service, character_store)
