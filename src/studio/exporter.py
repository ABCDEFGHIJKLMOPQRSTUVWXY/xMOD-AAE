# -*- coding: utf-8 -*-
"""导出器：把项目内所有行的当前音频按顺序拼接（含句前/句后静音），
编码 MP3/WAV，并生成时间轴 JSON。

统一目标格式：24 kHz / mono / 16-bit PCM。行音频格式不一致（例如来自不同
引擎或后处理）时用 ffmpeg 规整到目标格式再拼接；缺 ffmpeg 则显式失败。
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import uuid
import wave
from typing import Any, Callable

from studio.errors import StudioConflict, StudioError, StudioNotFound
from studio.params import params_from_storage

TARGET_CHANNELS = 1
TARGET_SAMPWIDTH = 2
TARGET_FRAMERATE = 24000

EXPORT_FORMATS = ("mp3", "wav")
_MEDIA_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav"}


def _wave_format(path: str) -> tuple[int, int, int]:
    with wave.open(path, "rb") as reader:
        return reader.getnchannels(), reader.getsampwidth(), reader.getframerate()


def _srt_timestamp(ms: int) -> str:
    total = max(0, int(ms))
    hours, rem = divmod(total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def build_srt(timeline: dict[str, Any]) -> str:
    """把导出时间轴转成 SRT 字幕（1 起始序号、空行分隔、UTF-8 文本）。"""
    entries: list[str] = []
    lines = timeline.get("lines") if isinstance(timeline, dict) else None
    if not isinstance(lines, list):
        return ""
    index = 0
    for line in lines:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        start = int(line.get("startMs") or 0)
        end = int(line.get("endMs") or 0)
        if end <= start:
            end = start + 1
        index += 1
        entries.append(
            f"{index}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n"
        )
    return "\n".join(entries)


def _read_standard_frames(path: str, ffmpeg: str, tmp_dir: str) -> bytes:
    """读取一行为目标格式 PCM 帧；格式不符时调用 ffmpeg 转换到临时 WAV。"""
    nchannels, sampwidth, framerate = _wave_format(path)
    if (nchannels, sampwidth, framerate) == (
        TARGET_CHANNELS,
        TARGET_SAMPWIDTH,
        TARGET_FRAMERATE,
    ):
        with wave.open(path, "rb") as reader:
            return reader.readframes(reader.getnframes())
    out_path = os.path.join(tmp_dir, f"conv-{uuid.uuid4().hex}.wav")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-i",
        path,
        "-vn",
        "-ar",
        str(TARGET_FRAMERATE),
        "-ac",
        str(TARGET_CHANNELS),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        out_path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=180)
    except FileNotFoundError as exc:
        raise StudioError(
            "行音频不是标准 24kHz/mono/16bit，且找不到 ffmpeg 无法转换",
            code="internal",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise StudioError("音频格式转换超时（ffmpeg）", code="internal") from exc
    if result.returncode != 0 or not os.path.isfile(out_path):
        stderr = result.stderr.decode("utf-8", errors="replace")
        raise StudioError(
            f"音频格式转换失败（ffmpeg 退出码 {result.returncode}）：{stderr[-400:]}",
            code="internal",
        )
    with wave.open(out_path, "rb") as reader:
        frames = reader.readframes(reader.getnframes())
    try:
        os.remove(out_path)
    except OSError:
        pass
    return frames


class StudioExporter:
    def __init__(
        self,
        store: Any,
        renderer: Any,
        cache_dir: str,
        studio_dir: str,
        get_setting: Callable[[str, str], str],
    ) -> None:
        self.store = store
        self.renderer = renderer
        self.cache_dir = cache_dir
        self.studio_dir = studio_dir
        self._get_setting = get_setting

    def _ffmpeg(self) -> str:
        try:
            value = self._get_setting("ffmpeg_path", "")
        except Exception:  # noqa: BLE001
            value = ""
        return (value or "").strip() or "ffmpeg"

    def _line_audio_path(self, line: dict[str, Any]) -> str:
        audio_key = str(line.get("audio_key") or "").strip()
        if not audio_key:
            return ""
        path = os.path.join(self.cache_dir, f"{audio_key}.wav")
        return path if os.path.isfile(path) and os.path.getsize(path) > 0 else ""

    def _needs_render(self, line: dict[str, Any]) -> bool:
        return line.get("status") != "ok" or not self._line_audio_path(line)

    def export_project(
        self,
        project_id: str,
        fmt: str = "mp3",
        auto_render: bool = True,
    ) -> dict[str, Any]:
        if fmt not in EXPORT_FORMATS:
            raise StudioError(f"不支持的导出格式：{fmt}")
        project = self.store.get_project(project_id)
        if project is None:
            raise StudioNotFound(f"项目不存在: {project_id}")
        lines = self.store.list_lines(project_id)
        if not lines:
            raise StudioConflict("项目没有可导出的句子")

        # 1) 补齐/渲染缺失或过期的行
        missing = [line for line in lines if self._needs_render(line)]
        if missing:
            if not auto_render:
                ids = ", ".join(str(line["id"]) for line in missing[:3])
                more = "…" if len(missing) > 3 else ""
                raise StudioConflict(
                    f"有 {len(missing)} 句尚未生成或已过期（{ids}{more}），"
                    "请先生成或允许自动渲染"
                )
            for line in missing:
                if int(line.get("locked") or 0):
                    raise StudioConflict(
                        f"锁定句子 {line['id']} 尚未生成或已过期，请解锁后重生成"
                    )
            for line in missing:
                self.renderer.render_line(line["id"])
            lines = self.store.list_lines(project_id)

        # 2) 角色名映射（未分配行走旁白）
        roles = {str(role["id"]): role for role in self.store.list_roles(project_id)}
        settings = {}
        try:
            settings = json.loads(project.get("settings_json") or "{}")
        except (TypeError, ValueError):
            settings = {}
        narrator_id = str(settings.get("narratorRoleId") or "")
        if narrator_id not in roles and roles:
            narrator_id = next(iter(roles))

        # 3) 拼接（24k mono s16）
        ffmpeg = self._ffmpeg()
        export_id = uuid.uuid4().hex
        export_dir = os.path.join(self.studio_dir, "exports", project_id)
        os.makedirs(export_dir, exist_ok=True)
        wav_tmp = os.path.join(export_dir, f".{export_id}.tmp.wav")
        timeline_lines: list[dict[str, Any]] = []
        cursor_ms = 0
        with tempfile.TemporaryDirectory() as tmp_dir:
            with wave.open(wav_tmp, "wb") as writer:
                writer.setnchannels(TARGET_CHANNELS)
                writer.setsampwidth(TARGET_SAMPWIDTH)
                writer.setframerate(TARGET_FRAMERATE)
                for line in lines:
                    audio_path = self._line_audio_path(line)
                    if not audio_path:
                        raise StudioConflict(
                            f"句子 {line['id']} 的音频文件缺失，请重新生成"
                        )
                    params = params_from_storage(line.get("params_json"))
                    frames = _read_standard_frames(audio_path, ffmpeg, tmp_dir)
                    duration_ms = int(round((len(frames) / 2) * 1000.0 / TARGET_FRAMERATE))
                    before_ms = int(params.pauseBeforeMs)
                    after_ms = int(params.pauseAfterMs)
                    if before_ms:
                        writer.writeframes(b"\x00\x00" * (before_ms * TARGET_FRAMERATE // 1000))
                        cursor_ms += before_ms
                    start_ms = cursor_ms
                    writer.writeframes(frames)
                    cursor_ms += duration_ms
                    end_ms = cursor_ms
                    timeline_lines.append(
                        {
                            "lineId": line["id"],
                            "idx": int(line["idx"]),
                            "roleId": line.get("role_id") or narrator_id or None,
                            "roleName": str(
                                (
                                    roles.get(str(line.get("role_id")))
                                    or roles.get(narrator_id)
                                    or {}
                                ).get("name")
                                or ""
                            ),
                            "kind": line.get("kind") or "narration",
                            "text": line.get("text") or "",
                            "startMs": start_ms,
                            "endMs": end_ms,
                        }
                    )
                    if after_ms:
                        writer.writeframes(b"\x00\x00" * (after_ms * TARGET_FRAMERATE // 1000))
                        cursor_ms += after_ms

        # 4) 编码/落盘
        ext = "mp3" if fmt == "mp3" else "wav"
        final_path = os.path.join(export_dir, f"{export_id}.{ext}")
        if fmt == "wav":
            os.replace(wav_tmp, final_path)
        else:
            from tts_engine.audio_converter import wav_to_mp3

            ok = wav_to_mp3(wav_tmp, final_path, ffmpeg)
            try:
                if os.path.exists(wav_tmp):
                    os.remove(wav_tmp)
            except OSError:
                pass
            if not ok or not os.path.isfile(final_path) or os.path.getsize(final_path) <= 0:
                raise StudioError(
                    "导出 MP3 失败（ffmpeg 不可用或编码失败）", code="internal"
                )

        timeline = {
            "projectId": project_id,
            "durationMs": cursor_ms,
            "lines": timeline_lines,
        }
        relative_path = os.path.join("exports", project_id, f"{export_id}.{ext}")
        row = self.store.insert_export(
            {
                "id": export_id,
                "project_id": project_id,
                "format": fmt,
                "path": relative_path,
                "timeline_json": json.dumps(timeline, ensure_ascii=False),
            }
        )
        self.store.touch_project(project_id)
        return {"export": row, "timeline": timeline}

    def export_file(self, export_id: str) -> tuple[str, str, str]:
        """返回 (绝对路径, media_type, 文件名)；校验路径在导出目录内。"""
        row = self.store.get_export(export_id)
        if row is None:
            raise StudioNotFound(f"导出记录不存在: {export_id}")
        root = os.path.abspath(self.studio_dir)
        path = os.path.abspath(os.path.join(root, str(row["path"])))
        try:
            inside = os.path.commonpath([root, path]) == root
        except ValueError:
            inside = False
        if not inside or not os.path.isfile(path) or os.path.getsize(path) <= 0:
            raise StudioNotFound("导出文件不存在（可能已被清理）")
        fmt = str(row.get("format") or "mp3")
        media_type = _MEDIA_TYPES.get(fmt, "application/octet-stream")
        return path, media_type, f"{export_id}.{fmt}"
