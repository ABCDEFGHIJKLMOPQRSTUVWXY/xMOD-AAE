# -*- coding: utf-8 -*-
"""Studio M2：角色音色样本流程（design-samples / 上传 / 选样固化 voiceclone，S-13）。"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import wave

import pytest

from studio.errors import StudioError, StudioNotFound, StudioProviderError
from tests.fixtures.doubles import wav_bytes
from tests.fixtures.studio import FakeStudioTTS, close_studio, make_studio

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="本机无 ffmpeg，跳过格式转换用例"
)


def _env(tmp_path, tts=None):
    fake = tts if tts is not None else FakeStudioTTS()
    service, store, character_store = make_studio(tmp_path, tts=fake)
    detail = service.create_project("样本测试", "你好。")
    role = service.create_role(
        detail["id"],
        name="设计者",
        voice_mode="voicedesign",
        voice_description="清亮活泼的女声",
    )
    return service, store, character_store, fake, detail, role


def test_generate_select_sample_fixes_voiceclone_and_stales_lines(tmp_path):
    service, _store, character_store, tts, detail, role = _env(tmp_path)
    try:
        pid = detail["id"]
        line_id = detail["lines"][0]["id"]
        service.patch_line(line_id, {"roleId": role["id"]})
        first = service.render_line(line_id)
        assert first["status"] == "ok"
        assert tts.calls[-1]["model"] == "mimo-v2.5-tts-voicedesign"
        assert tts.calls[-1]["user"] == "清亮活泼的女声"

        generated = service.generate_role_samples(
            role["id"], count=2, text="这是一段试音文本。"
        )
        assert generated["roleId"] == role["id"]
        assert len(generated["samples"]) == 2
        sample_ids = [item["sampleId"] for item in generated["samples"]]
        assert len(set(sample_ids)) == 2
        for item in generated["samples"]:
            assert item["audioUrl"] == f"/api/studio/samples/{item['sampleId']}/audio"
            assert item["durationMs"] == 200
            assert os.path.isfile(service.sample_audio_path(item["sampleId"]))
        call = tts.calls[-1]
        assert call["model"] == "mimo-v2.5-tts-voicedesign"
        assert call["user"] == "清亮活泼的女声"
        assert call["assistant"] == "这是一段试音文本。"
        assert call["voice"] is None

        chosen = sample_ids[0]
        chosen_path = service.sample_audio_path(chosen)
        with open(chosen_path, "rb") as handle:
            chosen_bytes = handle.read()

        updated_role = service.select_role_sample(role["id"], chosen)
        assert updated_role["voiceMode"] == "voiceclone"
        assert updated_role["voiceId"] == role["id"]
        stored = service.store.get_role(role["id"])
        assert stored["sample_path"] == os.path.join(
            "voices", pid, f"{role['id']}.wav"
        )
        assert stored["sample_hash"] == hashlib.sha256(chosen_bytes).hexdigest()
        final_path = os.path.join(service.studio_dir, stored["sample_path"])
        assert os.path.isfile(final_path)
        with open(final_path, "rb") as handle:
            assert handle.read() == chosen_bytes
        # 选中的候选被移除；另一条候选仍在，删除角色时清理
        with pytest.raises(StudioNotFound):
            service.sample_audio_path(chosen)
        assert os.path.isfile(service.sample_audio_path(sample_ids[1]))

        # 绑定的已生成行变 stale；再次渲染走 voiceclone + 样本 data URI
        after = {line["id"]: line for line in service.get_project(pid)["lines"]}
        assert after[line_id]["status"] == "stale"
        rendered = service.render_line(line_id)
        assert rendered["status"] == "ok"
        call = tts.calls[-1]
        assert call["model"] == "mimo-v2.5-tts-voiceclone"
        assert call["voice"].startswith("data:audio/wav;base64,")
        assert base64.b64decode(call["voice"].split(",", 1)[1]) == chosen_bytes

        service.delete_role(role["id"])
        assert not os.path.exists(
            os.path.join(service.samples.candidates_dir, f"{sample_ids[1]}.json")
        )
    finally:
        close_studio(service, character_store)


class _FailAt(FakeStudioTTS):
    def __init__(self, fail_at: int):
        super().__init__()
        self._seen = 0
        self._fail_at = fail_at

    def synthesize(self, **kwargs):
        self._seen += 1
        if self._seen == self._fail_at:
            from studio.errors import StudioProviderError

            raise StudioProviderError("模拟第二次试音失败")
        return super().synthesize(**kwargs)


def test_generate_samples_cleanup_on_partial_failure_and_validation(tmp_path):
    service, _store, character_store, _tts, detail, role = _env(
        tmp_path, tts=_FailAt(2)
    )
    try:
        with pytest.raises(StudioProviderError) as excinfo:
            service.generate_role_samples(role["id"], count=3)
        assert "模拟第二次试音失败" in excinfo.value.message
        leftovers = [
            name
            for name in os.listdir(service.samples.candidates_dir)
            if name.endswith((".wav", ".json"))
        ]
        assert leftovers == []

        narrator_id = detail["narratorRoleId"]
        with pytest.raises(StudioError) as excinfo:
            service.generate_role_samples(narrator_id)
        assert "没有音色描述" in excinfo.value.message

        with pytest.raises(StudioError):
            service.generate_role_samples(role["id"], count=0)
        with pytest.raises(StudioError):
            service.generate_role_samples(role["id"], count=6)
        with pytest.raises(StudioError):
            service.generate_role_samples(role["id"], text="长" * 201)
    finally:
        close_studio(service, character_store)


def test_upload_sample_base64_and_select(tmp_path):
    service, _store, character_store, _tts, detail, role = _env(tmp_path)
    try:
        raw = wav_bytes(seconds=5.0, sample_rate=24000)
        encoded = base64.b64encode(raw).decode("ascii")
        sample = service.upload_role_sample(
            role["id"], data_base64=encoded, filename="my-voice.wav"
        )
        assert sample["durationMs"] == 5000
        assert sample["audioUrl"] == f"/api/studio/samples/{sample['sampleId']}/audio"
        assert os.path.isfile(service.sample_audio_path(sample["sampleId"]))

        updated = service.select_role_sample(role["id"], sample["sampleId"])
        assert updated["voiceMode"] == "voiceclone"
        stored = service.store.get_role(role["id"])
        assert stored["sample_hash"] == hashlib.sha256(raw).hexdigest()
        with open(os.path.join(service.studio_dir, stored["sample_path"]), "rb") as handle:
            assert handle.read() == raw

        # data URI 前缀也接受
        other = wav_bytes(seconds=5.0, sample_rate=24000)
        data_uri = "data:audio/wav;base64," + base64.b64encode(other).decode("ascii")
        sample2 = service.upload_role_sample(role["id"], data_base64=data_uri)
        assert sample2["durationMs"] == 5000
        # 别的角色不能选本角色的候选样本
        other_role = service.create_role(
            detail["id"],
            name="别的角色",
            voice_mode="voicedesign",
            voice_description="另一个声音",
        )
        with pytest.raises(StudioNotFound):
            service.select_role_sample(other_role["id"], sample2["sampleId"])
        # 清理候选
        service.delete_project(detail["id"])
        assert not os.path.exists(
            os.path.join(service.samples.candidates_dir, f"{sample2['sampleId']}.wav")
        )
    finally:
        close_studio(service, character_store)


def test_upload_sample_rejects_bad_payloads(tmp_path):
    service, _store, character_store, _tts, _detail, role = _env(tmp_path)
    try:
        with pytest.raises(StudioError) as excinfo:
            service.upload_role_sample(role["id"], data_base64="")
        assert "不能为空" in excinfo.value.message
        with pytest.raises(StudioError) as excinfo:
            service.upload_role_sample(role["id"], data_base64="!!!not-base64!!!")
        assert "base64" in excinfo.value.message
        with pytest.raises(StudioError) as excinfo:
            service.upload_role_sample(
                role["id"],
                data_base64=base64.b64encode(b"plain text not audio").decode(),
            )
        assert "仅支持 WAV 或 MP3" in excinfo.value.message
        short = base64.b64encode(wav_bytes(seconds=1.0)).decode()
        with pytest.raises(StudioError) as excinfo:
            service.upload_role_sample(role["id"], data_base64=short)
        assert "时长" in excinfo.value.message
        too_long = base64.b64encode(wav_bytes(seconds=31.0)).decode()
        with pytest.raises(StudioError) as excinfo:
            service.upload_role_sample(role["id"], data_base64=too_long)
        assert "时长" in excinfo.value.message
        with pytest.raises(StudioError):
            service.upload_role_sample(
                role["id"], data_base64="A" * 12_000_001
            )
    finally:
        close_studio(service, character_store)


@requires_ffmpeg
def test_upload_sample_converts_nonstandard_wav(tmp_path):
    service, _store, character_store, _tts, _detail, role = _env(tmp_path)
    try:
        raw = wav_bytes(seconds=5.0, sample_rate=16000)
        sample = service.upload_role_sample(
            role["id"], data_base64=base64.b64encode(raw).decode()
        )
        assert sample["durationMs"] == 5000
        path = service.sample_audio_path(sample["sampleId"])
        with wave.open(path, "rb") as reader:
            assert (
                reader.getnchannels(),
                reader.getsampwidth(),
                reader.getframerate(),
            ) == (1, 2, 24000)
        service.select_role_sample(role["id"], sample["sampleId"])
        stored = service.store.get_role(role["id"])
        assert stored["voice_mode"] == "voiceclone"
    finally:
        close_studio(service, character_store)
