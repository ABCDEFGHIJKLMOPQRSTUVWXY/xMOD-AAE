# -*- coding: utf-8 -*-
"""Studio M2：角色音色样本（试音候选 / 上传 / 固化）。

- 候选样本临时存放在 ``studio/voices/_candidates/<sampleId>.wav``，
  旁边 ``<sampleId>.json`` 记录角色/项目/时长/来源；
- 选用（select-sample）时固化为 ``studio/voices/<projectId>/<roleId>.wav``，
  由 service 把角色切到 ``voice_mode=voiceclone`` 并记录 sha256；
- 上传支持 wav/mp3（base64），≤8MB、时长 5–30 秒；统一转成 24 kHz mono s16le WAV；
- 生成试音由 MiMo voicedesign 完成（同一描述、固定试听文本）。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import uuid
import wave
from datetime import datetime, timezone
from typing import Any, Callable

from studio.errors import StudioError, StudioNotFound
from studio.pitch_shift import is_wav_bytes
from studio.params import (
    MIMO_MODEL_VOICEDESIGN,
    validate_role_voice,
)
from studio.tts_client import SAMPLE_MAX_BYTES

_CANDIDATE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_UPLOAD_MAX_BYTES = 8 * 1024 * 1024  # 8 MB 原始上传上限（base64 后约 10.7 MB）
_UPLOAD_MIN_SEC = 5.0
_UPLOAD_MAX_SEC = 30.0
_GENERATED_MIN_SEC = 0.05
_GENERATED_MAX_SEC = 30.0
_TARGET_RATE = 24000
_TARGET_CHANNELS = 1
_TARGET_SAMPWIDTH = 2
DEFAULT_SAMPLE_TEXT = "这是一段用于固定音色的试音文本，请用自然、清晰的语气朗读。"


def _wav_format(raw: bytes) -> tuple[int, int, int]:
    with wave.open(io.BytesIO(raw), "rb") as reader:
        return reader.getnchannels(), reader.getsampwidth(), reader.getframerate()


def _std_wav_bytes(raw: bytes) -> bytes | None:
    """若是标准的 24kHz/mono/16bit WAV 原样返回，否则返回 None。"""
    if not is_wav_bytes(raw):
        return None
    try:
        nchannels, sampwidth, rate = _wav_format(raw)
    except Exception:  # noqa: BLE001 - 损坏 WAV 交给后续转换/报错
        return None
    if (nchannels, sampwidth, rate) == (
        _TARGET_CHANNELS,
        _TARGET_SAMPWIDTH,
        _TARGET_RATE,
    ):
        return raw
    return None


def _wav_duration_ms_bytes(raw: bytes) -> int:
    with wave.open(io.BytesIO(raw), "rb") as reader:
        frames = reader.getnframes()
        rate = reader.getframerate()
    if rate <= 0:
        raise StudioError("音频采样率非法", code="internal")
    return int(round(frames * 1000.0 / rate))


def _sniff_upload_kind(raw: bytes) -> str | None:
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "wav"
    if raw[:3] == b"ID3":
        return "mp3"
    if len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0:
        return "mp3"
    return None


class StudioSampleManager:
    def __init__(
        self,
        store: Any,
        tts_client: Any,
        studio_dir: str,
        get_setting: Callable[[str, str], str],
    ) -> None:
        self.store = store
        self.tts_client = tts_client
        self.studio_dir = studio_dir
        self._get_setting = get_setting or (lambda _key, default="": default)
        self.candidates_dir = os.path.join(studio_dir, "voices", "_candidates")
        os.makedirs(self.candidates_dir, exist_ok=True)

    def _ffmpeg(self) -> str:
        try:
            value = self._get_setting("ffmpeg_path", "")
        except Exception:  # noqa: BLE001
            value = ""
        return (value or "").strip() or "ffmpeg"

    # ── 转码/校验 ──────────────────────────────────────────────────
    def _convert_to_wav_bytes(self, raw: bytes, label: str = "音频") -> bytes:
        """把任意 ffmpeg 可解码的音频转成 24kHz mono s16le WAV。"""
        ffmpeg = self._ffmpeg()
        with tempfile.TemporaryDirectory(prefix="studio-sample-") as tmp_dir:
            src = os.path.join(tmp_dir, "input.bin")
            dst = os.path.join(tmp_dir, "output.wav")
            with open(src, "wb") as handle:
                handle.write(raw)
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-y",
                "-i",
                src,
                "-vn",
                "-ar",
                str(_TARGET_RATE),
                "-ac",
                str(_TARGET_CHANNELS),
                "-c:a",
                "pcm_s16le",
                "-f",
                "wav",
                dst,
            ]
            try:
                result = subprocess.run(cmd, capture_output=True, timeout=120)
            except FileNotFoundError as exc:
                raise StudioError(
                    f"{label}不是标准 WAV，且找不到 ffmpeg 无法转换；"
                    "请在设置中配置 ffmpeg_path",
                    code="internal",
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise StudioError(f"{label}转换超时（ffmpeg）", code="internal") from exc
            if result.returncode != 0 or not os.path.isfile(dst):
                stderr = result.stderr.decode("utf-8", errors="replace")[-500:]
                raise StudioError(
                    f"{label}无法解码（ffmpeg 退出码 {result.returncode}）：{stderr}",
                    code="invalid_request",
                )
            with open(dst, "rb") as handle:
                converted = handle.read()
        if not is_wav_bytes(converted):
            raise StudioError(f"{label}转码结果不是有效 WAV", code="invalid_request")
        return converted

    def _ensure_standard_wav(self, raw: bytes, label: str, *, allow_convert: bool) -> bytes:
        std = _std_wav_bytes(raw)
        if std is not None:
            return std
        if not allow_convert:
            raise StudioError(f"{label}不是标准 24kHz mono 16bit WAV", code="internal")
        return self._convert_to_wav_bytes(raw, label)

    # ── 候选样本读写 ───────────────────────────────────────────────
    def _candidate_paths(self, sample_id: str) -> tuple[str, str]:
        if not _CANDIDATE_ID_RE.match(str(sample_id or "")):
            raise StudioNotFound("试听样本不存在")
        wav = os.path.join(self.candidates_dir, f"{sample_id}.wav")
        meta = os.path.join(self.candidates_dir, f"{sample_id}.json")
        return wav, meta

    def _write_candidate(
        self,
        *,
        role: dict[str, Any],
        wav_bytes: bytes,
        source: str,
        duration_ms: int,
        filename: str = "",
    ) -> dict[str, Any]:
        sample_id = uuid.uuid4().hex
        wav_path, meta_path = self._candidate_paths(sample_id)
        meta = {
            "sampleId": sample_id,
            "roleId": role["id"],
            "projectId": role["project_id"],
            "source": source,
            "durationMs": duration_ms,
            "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "filename": filename[:120],
        }
        tmp_wav = wav_path + ".tmp"
        tmp_meta = meta_path + ".tmp"
        with open(tmp_wav, "wb") as handle:
            handle.write(wav_bytes)
        with open(tmp_meta, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False)
        os.replace(tmp_wav, wav_path)
        os.replace(tmp_meta, meta_path)
        return meta

    def _read_candidate_meta(self, sample_id: str) -> dict[str, Any]:
        _wav, meta_path = self._candidate_paths(sample_id)
        if not os.path.isfile(meta_path):
            raise StudioNotFound("试听样本不存在（可能已被选用或清理）")
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("bad meta")
            return data
        except (OSError, ValueError) as exc:
            raise StudioNotFound("试听样本元数据损坏") from exc

    def candidate_audio_path(self, sample_id: str) -> str:
        wav_path, meta_path = self._candidate_paths(sample_id)
        if not os.path.isfile(wav_path) or not os.path.isfile(meta_path):
            raise StudioNotFound("试听样本不存在")
        if os.path.getsize(wav_path) <= 0:
            raise StudioNotFound("试听样本文件为空")
        return wav_path

    def remove_candidate(self, sample_id: str) -> None:
        try:
            wav_path, meta_path = self._candidate_paths(sample_id)
        except StudioNotFound:
            return
        for path in (wav_path, meta_path):
            try:
                os.remove(path)
            except OSError:
                pass

    def _iter_meta(self) -> list[tuple[str, dict[str, Any]]]:
        result: list[tuple[str, dict[str, Any]]] = []
        try:
            names = list(os.listdir(self.candidates_dir))
        except OSError:
            return result
        for name in names:
            if not name.endswith(".json"):
                continue
            sample_id = name[: -len(".json")]
            if not _CANDIDATE_ID_RE.match(sample_id):
                continue
            try:
                with open(os.path.join(self.candidates_dir, name), "r", encoding="utf-8") as handle:
                    meta = json.load(handle)
                if isinstance(meta, dict):
                    result.append((sample_id, meta))
            except (OSError, ValueError):
                continue
        return result

    def drop_candidates_for_role(self, role_id: str) -> None:
        for sample_id, meta in self._iter_meta():
            if str(meta.get("roleId")) == str(role_id):
                self.remove_candidate(sample_id)

    def drop_candidates_for_project(self, project_id: str) -> None:
        for sample_id, meta in self._iter_meta():
            if str(meta.get("projectId")) == str(project_id):
                self.remove_candidate(sample_id)

    # ── 生成试音（voicedesign）──────────────────────────────────────
    def generate_design_samples(
        self,
        role: dict[str, Any],
        *,
        count: int = 3,
        text: str = "",
    ) -> list[dict[str, Any]]:
        description = str(role.get("voice_description") or "").strip()
        if not description:
            raise StudioError("该角色没有音色描述，无法生成试音样本；请先填写文字设计音色描述")
        try:
            validate_role_voice("voicedesign", "", description)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc
        sample_text = (text or "").strip() or DEFAULT_SAMPLE_TEXT
        if len(sample_text) > 200:
            raise StudioError("试音文本不能超过 200 字")
        count = int(count if count is not None else 3)
        if count < 1 or count > 5:
            raise StudioError("候选样本数量必须在 1–5 之间")
        created: list[dict[str, Any]] = []
        sample_ids: list[str] = []
        try:
            for _ in range(count):
                try:
                    raw = self.tts_client.synthesize(
                        model=MIMO_MODEL_VOICEDESIGN,
                        user_content=description,
                        assistant_content=sample_text,
                        audio_voice=None,
                    )
                except StudioError:
                    raise
                except Exception as exc:  # noqa: BLE001 - 统一转上游错误
                    from studio.errors import StudioProviderError

                    raise StudioProviderError(f"MiMo 试音生成失败：{exc}") from exc
                if not isinstance(raw, (bytes, bytearray)) or not raw:
                    from studio.errors import StudioProviderError

                    raise StudioProviderError("MiMo 试音返回空音频")
                raw = bytes(raw)
                if len(raw) > SAMPLE_MAX_BYTES:
                    raise StudioError("试音音频过大（超过样本上限）")
                wav = self._ensure_standard_wav(raw, "试音样本", allow_convert=True)
                if len(wav) > SAMPLE_MAX_BYTES:
                    raise StudioError("试音音频过大（超过样本上限）")
                duration_ms = _wav_duration_ms_bytes(wav)
                if not (
                    _GENERATED_MIN_SEC * 1000
                    <= duration_ms
                    <= _GENERATED_MAX_SEC * 1000
                ):
                    raise StudioError(
                        f"试音样本时长 {duration_ms} ms 不在允许范围内"
                        f"（{_GENERATED_MIN_SEC:g}–{_GENERATED_MAX_SEC:g} 秒）"
                    )
                meta = self._write_candidate(
                    role=role, wav_bytes=wav, source="design", duration_ms=duration_ms
                )
                sample_ids.append(meta["sampleId"])
                created.append(
                    {
                        "sampleId": meta["sampleId"],
                        "durationMs": duration_ms,
                        "source": "design",
                    }
                )
        except Exception:
            for sample_id in sample_ids:
                self.remove_candidate(sample_id)
            raise
        return created

    # ── 上传样本 ────────────────────────────────────────────────────
    def upload_sample(
        self,
        role: dict[str, Any],
        *,
        data_base64: str,
        filename: str = "",
    ) -> dict[str, Any]:
        raw_text = str(data_base64 or "").strip()
        if not raw_text:
            raise StudioError("样本内容不能为空")
        if len(raw_text) > 12_000_000:
            raise StudioError("样本过大（base64 超过 12MB 上限）")
        if raw_text.startswith("data:"):
            marker = ";base64,"
            index = raw_text.find(marker)
            if index < 0:
                raise StudioError("样本 data URI 缺少 base64 编码标记")
            raw_text = raw_text[index + len(marker) :]
        compact = re.sub(r"\s+", "", raw_text)
        try:
            raw = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise StudioError("样本 base64 解码失败") from exc
        if not raw:
            raise StudioError("样本内容为空")
        if len(raw) > _UPLOAD_MAX_BYTES:
            raise StudioError("样本文件过大（原始文件需 ≤ 8 MB）")
        kind = _sniff_upload_kind(raw)
        if kind is None:
            raise StudioError("仅支持 WAV 或 MP3 格式的样本")
        wav = self._ensure_standard_wav(raw, "上传样本", allow_convert=True)
        if len(wav) > SAMPLE_MAX_BYTES:
            raise StudioError("样本转成 WAV 后过大（超过样本上限）")
        duration_ms = _wav_duration_ms_bytes(wav)
        seconds = duration_ms / 1000.0
        if seconds < _UPLOAD_MIN_SEC or seconds > _UPLOAD_MAX_SEC:
            raise StudioError(
                f"样本时长 {seconds:.1f} 秒不在允许范围内（{_UPLOAD_MIN_SEC:g}–{_UPLOAD_MAX_SEC:g} 秒）"
            )
        meta = self._write_candidate(
            role=role,
            wav_bytes=wav,
            source="upload",
            duration_ms=duration_ms,
            filename=str(filename or ""),
        )
        return {
            "sampleId": meta["sampleId"],
            "durationMs": duration_ms,
            "source": "upload",
        }

    # ── 选用并固化 ─────────────────────────────────────────────────
    def read_candidate_for_select(
        self, role: dict[str, Any], sample_id: str
    ) -> tuple[bytes, int]:
        meta = self._read_candidate_meta(sample_id)
        if str(meta.get("roleId")) != str(role["id"]):
            raise StudioNotFound("该试听样本不属于当前角色")
        wav_path, _meta_path = self._candidate_paths(sample_id)
        if not os.path.isfile(wav_path):
            raise StudioNotFound("试听样本音频不存在")
        with open(wav_path, "rb") as handle:
            raw = handle.read()
        if not is_wav_bytes(raw) or len(raw) > SAMPLE_MAX_BYTES:
            raise StudioError("试听样本文件损坏或过大")
        duration_ms = _wav_duration_ms_bytes(raw)
        return raw, duration_ms

    def write_final_sample(
        self, project_id: str, role_id: str, wav_bytes: bytes
    ) -> tuple[str, str]:
        """写 ``studio/voices/<projectId>/<roleId>.wav``，返回 (相对 studio_dir 路径, sha256)。"""
        voices_root = os.path.abspath(os.path.join(self.studio_dir, "voices"))
        target_dir = os.path.abspath(os.path.join(voices_root, project_id))
        try:
            inside = os.path.commonpath([voices_root, target_dir]) == voices_root
        except ValueError:
            inside = False
        if not inside:
            raise StudioError("样本目标路径非法", code="internal")
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, f"{role_id}.wav")
        tmp = target + ".tmp"
        with open(tmp, "wb") as handle:
            handle.write(wav_bytes)
        os.replace(tmp, target)
        digest = hashlib.sha256(wav_bytes).hexdigest()
        rel = os.path.join("voices", project_id, f"{role_id}.wav")
        return rel, digest
