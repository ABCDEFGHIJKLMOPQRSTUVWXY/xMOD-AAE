# -*- coding: utf-8 -*-
"""Studio 测试替身：假 MiMo 客户端 + 服务装配 helper。"""
from __future__ import annotations

import os
import time
from typing import Any, Callable

from character_engine.character_store import CharacterStore
from studio.errors import StudioProviderError
from studio.service import StudioService
from studio.store import StudioStore
from tests.fixtures.doubles import wav_bytes

DEFAULT_STUDIO_WAV = wav_bytes(seconds=0.2, sample_rate=24000)


class FakeStudioTTS:
    """记录每次合成请求；可配置返回 WAV 与失败。"""

    def __init__(
        self,
        wav: bytes | None = None,
        *,
        fail_times: int = 0,
        fail_message: str = "模拟上游失败",
    ) -> None:
        self.wav = wav if wav is not None else DEFAULT_STUDIO_WAV
        self.calls: list[dict[str, Any]] = []
        self.fail_times = fail_times
        self.fail_message = fail_message

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def synthesize(
        self,
        *,
        model: str,
        user_content: str,
        assistant_content: str,
        audio_voice: str | None = None,
    ) -> bytes:
        self.calls.append(
            {
                "model": model,
                "user": user_content,
                "assistant": assistant_content,
                "voice": audio_voice,
            }
        )
        if self.fail_times > 0:
            self.fail_times -= 1
            raise StudioProviderError(self.fail_message)
        return self.wav


def make_studio(
    tmp_path,
    *,
    tts: Any = None,
    get_setting: Callable[[str, str], str] | None = None,
    llm_caller_factory: Callable[[dict[str, str]], Callable] | None = None,
) -> tuple[StudioService, StudioStore, CharacterStore]:
    """建隔离库 + StudioService（data_dir 在 tmp_path 下）。"""
    db_path = str(tmp_path / "store.db")
    character_store = CharacterStore(db_path)
    character_store.init_db()
    store = StudioStore(db_path)
    service = StudioService(
        store,
        data_dir=str(tmp_path / "app-data"),
        get_setting=get_setting or (lambda _key, default="": default),
        tts_client=tts if tts is not None else FakeStudioTTS(),
        llm_caller_factory=llm_caller_factory,
    )
    return service, store, character_store


def close_studio(service: StudioService, character_store: CharacterStore) -> None:
    try:
        service.store.close()
    finally:
        character_store.close()


def wait_job(service: StudioService, job_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = service.get_job(job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"任务 {job_id} 未在 {timeout}s 内结束")


def write_sample(service: StudioService, project_id: str, role_id: str, raw: bytes) -> tuple[str, str]:
    """在 studio/voices/<project_id>/<role_id>.wav 写入样本，返回 (相对路径, sha256)。"""
    import hashlib

    rel = os.path.join("voices", project_id, f"{role_id}.wav")
    path = os.path.join(service.studio_dir, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(raw)
    return rel, hashlib.sha256(raw).hexdigest()
