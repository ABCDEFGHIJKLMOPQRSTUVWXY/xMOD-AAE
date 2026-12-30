# -*- coding: utf-8 -*-
"""单句渲染器：参数 → 缓存指纹 → MiMo 合成 → 后处理 → takes/状态机。

缓存语义（与设计文档 §4.2 对齐）：
- 缓存键 = ``CacheManager.get_cache_key(text, voice, 1.0, "mimo", fingerprint)``；
- ``fingerprint``（进 voice_params）只含真正影响输出的语义字段：模型、user
  内容、assistant 内容（含风格标签与行内标签）、半音/音量/版本；样本用
  ``sampleHash`` 而不是本地路径；
- 普通渲染命中缓存不调用 MiMo；``force=True`` 跳过缓存重新掷骰子，产物写到
  独立文件（``<key>-<nonce>.wav``），不覆盖旧 take 共用的文件。
- 任何失败都把行置 ``failed``（保留旧 audio_key），并向上抛出 StudioError。
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from typing import Any, Callable

from studio.errors import StudioError, StudioNotFound, StudioProviderError
from studio.params import (
    build_assistant_text,
    build_cache_fingerprint,
    build_user_content,
    effective_rate_mode,
    mimo_model_for,
    params_from_storage,
    params_to_storage,
    validate_params_for_text,
    validate_role_voice,
)
from studio.pitch_shift import (
    apply_post_processing,
    build_audio_filter,
    is_wav_bytes,
    wav_duration_ms,
)
from studio.tts_client import SAMPLE_MAX_BYTES, audio_data_uri

ERROR_MAX_CHARS = 500


def _playable(path: str | None) -> bool:
    try:
        return bool(path) and os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def _remove_quiet(path: str | None) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _short_error(message: str) -> str:
    cleaned = " ".join(str(message or "").split())
    return cleaned[:ERROR_MAX_CHARS]


class StudioRenderer:
    def __init__(
        self,
        store: Any,
        cache: Any,
        cache_dir: str,
        studio_dir: str,
        get_setting: Callable[[str, str], str],
        tts_client: Any,
    ) -> None:
        self.store = store
        self.cache = cache
        self.cache_dir = cache_dir
        self.studio_dir = studio_dir
        self._get_setting = get_setting
        self.tts_client = tts_client
        os.makedirs(self.cache_dir, exist_ok=True)

    # ── 路径/角色辅助 ────────────────────────────────────────────
    def _ffmpeg(self) -> str:
        try:
            value = self._get_setting("ffmpeg_path", "")
        except Exception:  # noqa: BLE001 - 读设置失败按 PATH 查找
            value = ""
        return (value or "").strip() or "ffmpeg"

    def _project_settings(self, project: dict[str, Any]) -> dict[str, Any]:
        raw = project.get("settings_json") or "{}"
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except (TypeError, ValueError):
            return {}

    def resolve_role(self, project: dict[str, Any], line: dict[str, Any]) -> dict[str, Any]:
        """行角色 → 角色行；未分配（NULL）时回退到项目旁白角色。"""
        role_id = line.get("role_id")
        if not role_id:
            role_id = self._project_settings(project).get("narratorRoleId") or ""
        role = self.store.get_role(str(role_id)) if role_id else None
        if role is None:
            raise StudioError("该句未分配角色，且找不到项目旁白角色")
        if role.get("project_id") != project.get("id"):
            raise StudioError("角色不属于当前项目")
        return role

    def _sample_data_uri(self, role: dict[str, Any]) -> str:
        rel = str(role.get("sample_path") or "").strip()
        if not rel:
            raise StudioError("克隆模式缺少音色样本（样本生成在 M2 提供）")
        root = os.path.abspath(self.studio_dir)
        path = os.path.abspath(os.path.join(root, rel))
        try:
            if os.path.commonpath([root, path]) != root:
                raise StudioError("音色样本路径越界")
        except ValueError as exc:
            raise StudioError("音色样本路径非法") from exc
        if not os.path.isfile(path):
            raise StudioError("音色样本文件不存在，请重新生成角色样本")
        with open(path, "rb") as handle:
            raw = handle.read()
        if len(raw) > SAMPLE_MAX_BYTES:
            raise StudioError("音色样本过大（base64 后超过 10MB 上限）")
        expected = str(role.get("sample_hash") or "").strip()
        if expected and hashlib.sha256(raw).hexdigest() != expected:
            raise StudioError("音色样本与记录的哈希不一致，请重新选择/生成样本")
        mime = "audio/wav" if path.lower().endswith(".wav") else "audio/mpeg"
        return audio_data_uri(raw, mime)

    def _mark_failed(self, line_id: str, message: str) -> None:
        try:
            self.store.update_line(
                line_id, {"status": "failed", "error": _short_error(message)}
            )
        except Exception:  # noqa: BLE001 - 失败记账不能再掩盖原始错误
            pass

    # ── 主流程 ──────────────────────────────────────────────────
    def render_line(self, line_id: str, force: bool = False) -> dict[str, Any]:
        line = self.store.get_line(line_id)
        if line is None:
            raise StudioNotFound(f"句子不存在: {line_id}")
        try:
            return self._render_line(line, force=force)
        except StudioError as exc:
            self._mark_failed(line_id, exc.message)
            raise
        except ValueError as exc:
            self._mark_failed(line_id, str(exc))
            raise StudioError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 未预期异常也要落到行状态
            message = f"{type(exc).__name__}: {exc}"
            self._mark_failed(line_id, message)
            raise StudioError(message, code="internal") from exc

    def _render_line(self, line: dict[str, Any], force: bool) -> dict[str, Any]:
        project = self.store.get_project(line["project_id"])
        if project is None:
            raise StudioNotFound(f"项目不存在: {line['project_id']}")
        role = self.resolve_role(project, line)
        params = params_from_storage(line.get("params_json"))
        validate_params_for_text(line["text"], params)
        mode = str(role.get("voice_mode") or "preset")
        validate_role_voice(mode, str(role.get("voice_id") or ""), str(role.get("voice_description") or ""))

        assistant_text = build_assistant_text(line["text"], params)
        user_content = build_user_content(role, params)
        fingerprint = build_cache_fingerprint(role, params, assistant_text)
        voice_key = str(role["voice_id"]) if mode == "preset" else str(role["id"])
        base_key = self.cache.get_cache_key(
            line["text"], voice_key, 1.0, "mimo", fingerprint
        )
        cached_path = os.path.join(self.cache_dir, f"{base_key}.wav")

        if not force and _playable(cached_path):
            cache_key = base_key
            final_path = cached_path
        else:
            audio_voice: str | None
            if mode == "preset":
                audio_voice = str(role.get("voice_id") or "")
            elif mode == "voiceclone":
                audio_voice = self._sample_data_uri(role)
            else:
                audio_voice = None
            model = mimo_model_for(mode)
            wav_bytes = self.tts_client.synthesize(
                model=model,
                user_content=user_content,
                assistant_content=assistant_text,
                audio_voice=audio_voice,
            )
            if not is_wav_bytes(wav_bytes):
                raise StudioProviderError("MiMo 返回的不是 WAV 音频")
            token = uuid.uuid4().hex[:8]
            cache_key = f"{base_key}-{token}" if force else base_key
            final_path = os.path.join(self.cache_dir, f"{cache_key}.wav")
            raw_tmp = os.path.join(self.cache_dir, f".{cache_key}.{token}.raw.tmp")
            out_tmp = os.path.join(self.cache_dir, f".{cache_key}.{token}.out.tmp")
            with open(raw_tmp, "wb") as handle:
                handle.write(wav_bytes)
            try:
                atempo_rate = (
                    params.rate
                    if effective_rate_mode(mode, params) == "atempo"
                    else 1.0
                )
                if (
                    build_audio_filter(
                        params.pitchSt, params.volumeDb, atempo_rate
                    )
                    is None
                ):
                    os.replace(raw_tmp, final_path)
                else:
                    apply_post_processing(
                        raw_tmp,
                        out_tmp,
                        pitch_st=params.pitchSt,
                        volume_db=params.volumeDb,
                        rate=atempo_rate,
                        ffmpeg_path=self._ffmpeg(),
                    )
                    os.replace(out_tmp, final_path)
            finally:
                _remove_quiet(raw_tmp)
                _remove_quiet(out_tmp)

        try:
            duration_ms = wav_duration_ms(final_path)
        except Exception as exc:  # noqa: BLE001
            raise StudioError(f"合成产物 WAV 无法解析：{exc}", code="internal") from exc

        self._store_take_and_line(
            line, role, params, cache_key, duration_ms
        )
        updated = self.store.get_line(line["id"]) or line
        return updated

    def _store_take_and_line(
        self,
        line: dict[str, Any],
        role: dict[str, Any],
        params: Any,
        cache_key: str,
        duration_ms: int,
    ) -> None:
        compact = json.dumps(params_to_storage(params), ensure_ascii=False)
        line_id = line["id"]
        takes = self.store.list_takes(line_id)
        existing = next((t for t in takes if t["cache_key"] == cache_key), None)
        if existing is not None:
            self.store.mark_take_selected(line_id, existing["id"])
        else:
            take_id = uuid.uuid4().hex
            self.store.clear_take_selection(line_id)
            self.store.insert_take(
                {
                    "id": take_id,
                    "line_id": line_id,
                    "cache_key": cache_key,
                    "audio_path": f"{cache_key}.wav",
                    "params_json": compact,
                    "selected": True,
                }
            )
        self.store.update_line(
            line_id,
            {
                "status": "ok",
                "audio_key": cache_key,
                "duration_ms": duration_ms,
                "error": "",
                "params_json": compact,
            },
        )
        self.store.touch_project(line["project_id"])
