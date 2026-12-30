# -*- coding: utf-8 -*-
"""Studio 渲染器（S-06）：缓存、force、失败、takes、三种音色模式与后处理。"""
from __future__ import annotations

import base64
import os
import subprocess

import pytest

from studio.errors import StudioError, StudioProviderError
from studio.params import params_from_storage
from studio.pitch_shift import wav_duration_ms
from tests.fixtures.doubles import wav_bytes
from tests.fixtures.studio import (
    FakeStudioTTS,
    close_studio,
    make_studio,
    write_sample,
)


def _ffmpeg_ready() -> bool:
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, timeout=15
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and b"rubberband" in result.stdout


requires_ffmpeg = pytest.mark.skipif(
    not _ffmpeg_ready(), reason="本机 ffmpeg 不含 rubberband 滤镜"
)


@pytest.fixture
def env(tmp_path):
    tts = FakeStudioTTS()
    service, store, character_store = make_studio(tmp_path, tts=tts)
    yield service, store, tts
    close_studio(service, character_store)


def _project(service, text="她推门进来。"):
    return service.create_project("测试", text)


# ── 基本渲染与缓存 ──────────────────────────────────────────────
def test_render_line_preset_basic_and_cache_hit(env):
    service, _store, tts = env
    project = _project(service)
    line_id = project["lines"][0]["id"]
    line = service.render_line(line_id)
    assert line["status"] == "ok"
    assert line["error"] == ""
    assert line["durationMs"] == 200
    assert line["audioKey"] and "-" not in line["audioKey"]
    assert line["audioUrl"] == f"/api/studio/lines/{line_id}/audio"
    assert tts.call_count == 1
    call = tts.calls[0]
    assert call["model"] == "mimo-v2.5-tts"
    assert call["user"] == ""  # 中性参数不发 user 指令
    assert call["assistant"] == "她推门进来。"
    assert call["voice"] == "冰糖"

    takes = service.list_takes(line_id)
    assert len(takes) == 1 and takes[0]["selected"] is True
    audio_path = service.line_audio_path(line_id)
    assert os.path.isfile(audio_path)

    # 同参数再渲染：命中缓存，不再调用 MiMo，不新增 take
    again = service.render_line(line_id)
    assert tts.call_count == 1
    assert again["audioKey"] == line["audioKey"]
    assert len(service.list_takes(line_id)) == 1


def test_render_line_sends_emotion_instruction_and_tags(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    service.patch_line(
        line_id,
        {
            "params": {
                "emotion": {"tags": ["悲伤", "压低"], "intensity": 1.5, "text": "低声一些"},
                "inlineTags": [{"at": 1, "tag": "（叹气）"}],
            }
        },
    )
    service.render_line(line_id)
    call = tts.calls[-1]
    assert call["model"] == "mimo-v2.5-tts"
    assert "低声一些" in call["user"]
    assert "悲伤、压低" in call["user"]
    assert "语速" not in call["user"]  # 语速不进入 MiMo 指令
    assert call["assistant"] == "(悲伤 压低)你（叹气）好。"
    assert call["voice"] == "冰糖"


def test_force_render_creates_new_take_without_clobbering_old_file(env):
    service, _store, tts = env
    project = _project(service)
    line_id = project["lines"][0]["id"]
    first = service.render_line(line_id)
    first_path = service.line_audio_path(line_id)
    second = service.render_line(line_id, force=True)
    assert tts.call_count == 2
    assert second["audioKey"] != first["audioKey"]
    assert second["audioKey"].startswith(first["audioKey"] + "-")
    assert os.path.isfile(first_path)  # 旧 take 文件仍在
    assert os.path.isfile(service.line_audio_path(line_id))
    takes = service.list_takes(line_id)
    assert len(takes) == 2
    assert [take["selected"] for take in takes] == [True, False]
    assert takes[0]["cacheKey"] == second["audioKey"]


def test_changed_params_invalidate_and_create_history(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    first = service.render_line(line_id)
    patched = service.patch_line(line_id, {"params": {"emotion": {"tags": ["开心"]}}})
    assert patched["status"] == "stale"
    second = service.render_line(line_id)
    assert tts.call_count == 2
    assert second["audioKey"] != first["audioKey"]
    assert tts.calls[-1]["assistant"] == "(开心)你好。"
    takes = service.list_takes(line_id)
    assert len(takes) == 2
    # 切回旧 take：行参数同步回旧快照
    old_take = next(take for take in takes if take["cacheKey"] == first["audioKey"])
    selected = service.select_take(line_id, old_take["id"])
    assert selected["audioKey"] == first["audioKey"]
    assert selected["params"]["emotion"]["tags"] == []
    assert selected["status"] == "ok"


def test_failure_marks_line_failed_and_keeps_previous_audio(env):
    service, _store, tts = env
    project = _project(service)
    line_id = project["lines"][0]["id"]
    first = service.render_line(line_id)
    tts.fail_times = 1
    with pytest.raises(StudioError) as excinfo:
        service.render_line(line_id, force=True)
    assert excinfo.value.code == "provider_unavailable"
    failed = service.get_project(project["id"])["lines"][0]
    assert failed["status"] == "failed"
    assert "模拟上游失败" in failed["error"]
    assert failed["audioKey"] == first["audioKey"]  # 旧选中音频保留
    # 下一次成功渲染恢复 ok 并清空错误
    tts.fail_times = 0
    recovered = service.render_line(line_id)
    assert recovered["status"] == "ok" and recovered["error"] == ""
    assert recovered["durationMs"] == 200


def test_render_failure_without_previous_audio(env):
    service, _store, tts = env
    project = _project(service)
    line_id = project["lines"][0]["id"]
    tts.fail_times = 1
    with pytest.raises(StudioError):
        service.render_line(line_id)
    line = service.get_project(project["id"])["lines"][0]
    assert line["status"] == "failed" and line["audioKey"] == ""
    with pytest.raises(StudioError):
        service.line_audio_path(line_id)


def test_unassigned_dialogue_renders_with_narrator_voice(env):
    service, _store, tts = env
    project = _project(service, "“你好。”")
    line = project["lines"][0]
    assert line["kind"] == "dialogue" and line["roleId"] is None
    rendered = service.render_line(line["id"])
    assert rendered["status"] == "ok"
    assert tts.calls[-1]["voice"] == "冰糖"


# ── 音色模式 ────────────────────────────────────────────────────
def test_voicedesign_role_uses_description_and_ignores_instruction_only_params(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    pid = project["id"]
    role = service.create_role(
        pid, name="设计者", voice_mode="voicedesign", voice_description="清亮活泼的女声"
    )
    line_id = project["lines"][0]["id"]
    service.patch_line(line_id, {"roleId": role["id"]})
    first = service.render_line(line_id)
    call = tts.calls[-1]
    assert call["model"] == "mimo-v2.5-tts-voicedesign"
    assert call["user"] == "清亮活泼的女声"
    assert call["assistant"] == "你好。"
    assert call["voice"] is None

    # 强度/指导不发送 → 指纹不变，再渲染命中缓存不调 MiMo
    service.patch_line(
        line_id,
        {"params": {"emotion": {"intensity": 1.8, "text": "缓慢"}}},
    )
    again = service.render_line(line_id)
    assert tts.call_count == 1
    assert again["audioKey"] == first["audioKey"]
    assert again["status"] == "ok"

    # 标签进入 assistant 前缀 → 指纹变化 → 重新调用
    service.patch_line(line_id, {"params": {"emotion": {"tags": ["悲伤"]}}})
    service.render_line(line_id)
    assert tts.call_count == 2
    assert tts.calls[-1]["assistant"] == "(悲伤)你好。"


def test_instruction_rate_mode_uses_prompt_and_skips_atempo(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    base = service.render_line(line_id)
    assert base["durationMs"] == 200

    service.patch_line(
        line_id, {"params": {"rate": 0.8, "rateMode": "instruction"}}
    )
    rendered = service.render_line(line_id)
    assert rendered["status"] == "ok"
    assert tts.call_count == 2
    assert tts.calls[-1]["user"] == "用自然的语气说话，语速比平时慢20%。"
    # 指令模式不跑 atempo：原始 200ms WAV 原样落盘
    assert rendered["durationMs"] == 200
    assert rendered["audioKey"] != base["audioKey"]

    # 切回 atempo 是不同指纹（重新调用），但需 ffmpeg，这里只断言参数变更被记录
    changed = service.patch_line(
        line_id, {"params": {"rate": 0.8, "rateMode": "atempo"}}
    )
    assert changed["status"] == "stale"
    assert changed["params"]["rateMode"] == "atempo"


@requires_ffmpeg
def test_voicedesign_rate_change_is_post_processed(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    pid = project["id"]
    role = service.create_role(
        pid, name="设计者", voice_mode="voicedesign", voice_description="清亮活泼的女声"
    )
    line_id = project["lines"][0]["id"]
    service.patch_line(line_id, {"roleId": role["id"]})
    first = service.render_line(line_id)
    assert first["durationMs"] == 200
    assert tts.calls[-1]["user"] == "清亮活泼的女声"

    service.patch_line(line_id, {"params": {"rate": 0.8}})
    slower = service.render_line(line_id)
    assert slower["status"] == "ok"
    assert tts.call_count == 2
    assert tts.calls[-1]["user"] == "清亮活泼的女声"  # 语速不进指令
    assert slower["audioKey"] != first["audioKey"]
    assert slower["durationMs"] == pytest.approx(250, abs=20)

    # voicedesign 无法发送语速指令：切到 instruction 仍按 atempo 处理，
    # 生效指纹与 atempo 相同 → 命中上一条缓存，不重新调用
    service.patch_line(
        line_id, {"params": {"rate": 0.8, "rateMode": "instruction"}}
    )
    fallback = service.render_line(line_id)
    assert tts.call_count == 2
    assert fallback["audioKey"] == slower["audioKey"]
    assert fallback["durationMs"] == pytest.approx(250, abs=20)
    assert tts.calls[-1]["user"] == "清亮活泼的女声"


def test_voiceclone_role_sends_sample_data_uri(env):
    service, store, tts = env
    project = _project(service, "你好。")
    pid = project["id"]
    sample_raw = wav_bytes(seconds=0.1, sample_rate=24000, freq=330.0)
    rel, digest = write_sample(service, pid, "clone-role", sample_raw)
    store.create_role(
        {
            "id": "clone-role",
            "project_id": pid,
            "name": "克隆者",
            "voice_mode": "voiceclone",
            "voice_id": "sample-a",
            "sample_path": rel,
            "sample_hash": digest,
        }
    )
    line_id = project["lines"][0]["id"]
    service.patch_line(line_id, {"roleId": "clone-role"})
    rendered = service.render_line(line_id)
    assert rendered["status"] == "ok"
    call = tts.calls[-1]
    assert call["model"] == "mimo-v2.5-tts-voiceclone"
    assert call["voice"].startswith("data:audio/wav;base64,")
    decoded = base64.b64decode(call["voice"].split(",", 1)[1])
    assert decoded == sample_raw


def test_voiceclone_hash_mismatch_and_missing_sample_fail(env):
    service, store, tts = env
    project = _project(service, "你好。")
    pid = project["id"]
    sample_raw = wav_bytes(seconds=0.1, sample_rate=24000)
    rel, _digest = write_sample(service, pid, "clone-bad", sample_raw)
    store.create_role(
        {
            "id": "clone-bad",
            "project_id": pid,
            "name": "坏样本",
            "voice_mode": "voiceclone",
            "voice_id": "sample-b",
            "sample_path": rel,
            "sample_hash": "0" * 64,
        }
    )
    line_id = project["lines"][0]["id"]
    service.patch_line(line_id, {"roleId": "clone-bad"})
    with pytest.raises(StudioError) as excinfo:
        service.render_line(line_id)
    assert "哈希" in excinfo.value.message
    assert tts.call_count == 0
    assert service.get_project(pid)["lines"][0]["status"] == "failed"

    store.update_role("clone-bad", {"sample_hash": "", "sample_path": "voices/none.wav"})
    with pytest.raises(StudioError) as excinfo:
        service.render_line(line_id)
    assert "不存在" in excinfo.value.message


def test_missing_role_and_foreign_role_rejected(env):
    service, store, _tts = env
    first = service.create_project("一", "你好。")
    second = service.create_project("二", "你好。")
    line_id = first["lines"][0]["id"]
    store.update_line(line_id, {"role_id": None})
    # 未分配时回退项目旁白，仍可渲染
    assert service.render_line(line_id)["status"] == "ok"
    # 角色不属于项目 → 渲染失败
    foreign_role_id = second["roles"][0]["id"]
    store.update_line(line_id, {"role_id": foreign_role_id})
    with pytest.raises(StudioError) as excinfo:
        service.render_line(line_id)
    assert "不属于" in excinfo.value.message


# ── 后处理（需要本机 ffmpeg + rubberband）────────────────────────
@requires_ffmpeg
def test_pitch_shift_post_processing_keeps_duration(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    base = service.render_line(line_id)  # 0 半音：无后处理
    base_duration = base["durationMs"]
    assert base_duration == 200

    service.patch_line(line_id, {"params": {"pitchSt": 2.0}})
    shifted = service.render_line(line_id)
    assert shifted["status"] == "ok"
    assert tts.call_count == 2
    assert shifted["audioKey"] != base["audioKey"]
    assert abs(shifted["durationMs"] - base_duration) <= 20
    assert wav_duration_ms(service.line_audio_path(line_id)) == shifted["durationMs"]

    service.patch_line(line_id, {"params": {"pitchSt": 2.0, "volumeDb": -3.0}})
    service.render_line(line_id)
    assert tts.call_count == 3


@requires_ffmpeg
def test_rate_is_applied_by_local_post_processing(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    base = service.render_line(line_id)
    assert base["durationMs"] == 200
    assert tts.calls[-1]["user"] == ""

    service.patch_line(line_id, {"params": {"rate": 0.8}})
    slower = service.render_line(line_id)
    assert slower["status"] == "ok"
    assert tts.call_count == 2
    assert tts.calls[-1]["user"] == ""  # 语速不进 MiMo 指令
    assert slower["audioKey"] != base["audioKey"]
    assert slower["durationMs"] == pytest.approx(250, abs=20)

    service.patch_line(line_id, {"params": {"rate": 1.25}})
    faster = service.render_line(line_id)
    assert tts.call_count == 3
    assert faster["durationMs"] == pytest.approx(160, abs=20)


@requires_ffmpeg
def test_pitch_shift_failure_marks_line_failed(env, monkeypatch):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    service.render_line(line_id)
    service.patch_line(line_id, {"params": {"pitchSt": 2.0}})
    service._get_setting = lambda key, default="": (
        "definitely-missing-ffmpeg" if key == "ffmpeg_path" else default
    )
    service.renderer._get_setting = service._get_setting
    with pytest.raises(StudioError) as excinfo:
        service.render_line(line_id)
    assert "ffmpeg" in excinfo.value.message
    line = service.get_project(project["id"])["lines"][0]
    assert line["status"] == "failed"
    assert line["audioKey"]  # 旧音频仍保留


# ── takes 删除与回退 ────────────────────────────────────────────
def test_delete_take_falls_back_to_latest_remaining_or_pending(env):
    service, _store, tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    first = service.render_line(line_id)
    second = service.render_line(line_id, force=True)
    takes = service.list_takes(line_id)
    selected = next(take for take in takes if take["selected"])
    assert selected["cacheKey"] == second["audioKey"]
    after_delete = service.delete_take(line_id, selected["id"])
    assert after_delete["audioKey"] == first["audioKey"]
    assert after_delete["status"] == "ok"
    remaining = service.list_takes(line_id)
    assert len(remaining) == 1
    after_last = service.delete_take(line_id, remaining[0]["id"])
    assert after_last["audioKey"] == ""
    assert after_last["status"] == "pending"
    assert service.list_takes(line_id) == []


def test_select_missing_take_errors(env):
    service, _store, _tts = env
    project = _project(service)
    line_id = project["lines"][0]["id"]
    service.render_line(line_id)
    other = _project(service, "别的。")
    with pytest.raises(StudioError):
        service.select_take(line_id, "missing")
    with pytest.raises(StudioError):
        service.select_take(other["lines"][0]["id"], service.list_takes(line_id)[0]["id"])


def test_take_snapshot_round_trips_params(env):
    service, _store, _tts = env
    project = _project(service, "你好。")
    line_id = project["lines"][0]["id"]
    service.patch_line(line_id, {"params": {"pitchSt": 1.5, "emotion": {"tags": ["开心"]}}})
    service.render_line(line_id)
    take = service.list_takes(line_id)[0]
    parsed = params_from_storage(take["params"])
    assert parsed.pitchSt == 1.5 and parsed.emotion.tags == ["开心"]
