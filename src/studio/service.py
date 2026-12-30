# -*- coding: utf-8 -*-
"""Studio 业务编排：项目/角色/行/任务/导出。

端点只做 HTTP → 服务方法 → 响应模型；所有校验错误一律抛 :class:`StudioError`
（``code`` 与契约 ErrorCode 同名），由端点统一转成契约错误信封。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import uuid
from collections import OrderedDict
from typing import Any, Callable

from studio.errors import StudioConflict, StudioError, StudioNotFound
from studio.exporter import StudioExporter
from studio.labeler import StudioLabeler
from studio.params import (
    LINE_TEXT_MAX_LEN,
    TAG_MAX_LEN,
    VOICE_MODES,
    build_cache_fingerprint,  # noqa: F401 - 供测试/审计引用
    emotion_tag_groups,
    normalize_params,
    params_from_storage,
    params_to_api,
    params_to_storage,
    validate_params_for_text,
    validate_role_voice,
)
from studio.renderer import StudioRenderer
from studio.samples import StudioSampleManager
from studio.splitter import plan_split, split_text
from studio.store import StudioStore
from studio.tts_client import MiMoStudioClient
from tts_engine.cache_manager import CacheManager

_PROJECT_TITLE_MAX = 120
_ROLE_NAME_MAX = 40
_ROLE_ALIAS_MAX = 120
_VOICE_DESC_MAX = 2000
_VOICE_ID_MAX = 200
_AUDIO_KEY_RE = re.compile(r"^[0-9a-f]{32}(-[0-9a-f]{8})?$")
_TAKE_FILE_RE = re.compile(r"^[0-9a-f]{32}(-[0-9a-f]{8})?\.wav$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_ROLE_PALETTE = (
    "#5b8def",
    "#e07a5f",
    "#3d9970",
    "#b07d62",
    "#9b5de5",
    "#d97706",
    "#2a9d8f",
    "#c2410c",
)
_NARRATOR_COLOR = "#64748b"
_ACTIVE_JOB_STATES = ("queued", "running")
_JOB_HISTORY_LIMIT = 20


def _clean_line(value: Any) -> str:
    return " ".join(str(value or "").split())


class StudioService:
    def __init__(
        self,
        store: StudioStore,
        *,
        data_dir: str,
        get_setting: Callable[[str, str], str] | None = None,
        tts_client: Any = None,
        cache: Any = None,
        llm_caller_factory: Callable[[dict[str, str]], Callable] | None = None,
    ) -> None:
        self.store = store
        self.data_dir = data_dir
        self._get_setting = get_setting or (lambda _key, default="": default)
        self.studio_dir = os.path.join(data_dir, "studio")
        self.cache_dir = os.path.join(data_dir, "cache", "studio")
        os.makedirs(self.studio_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)
        self.cache = cache or CacheManager(self.cache_dir, max_size_mb=500, file_ext="wav")
        self.tts_client = tts_client or MiMoStudioClient(
            lambda: self._get_setting("mimo_api_key", "")
        )
        self.renderer = StudioRenderer(
            store=store,
            cache=self.cache,
            cache_dir=self.cache_dir,
            studio_dir=self.studio_dir,
            get_setting=self._get_setting,
            tts_client=self.tts_client,
        )
        self.exporter = StudioExporter(
            store=store,
            renderer=self.renderer,
            cache_dir=self.cache_dir,
            studio_dir=self.studio_dir,
            get_setting=self._get_setting,
        )
        self.samples = StudioSampleManager(
            store=store,
            tts_client=self.tts_client,
            studio_dir=self.studio_dir,
            get_setting=self._get_setting,
        )
        self.labeler = StudioLabeler(
            store=store,
            get_setting=self._get_setting,
            caller_factory=llm_caller_factory,
        )
        self._jobs: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._jobs_lock = threading.Lock()

    # ── 通用辅助 ────────────────────────────────────────────────
    def _require_project(self, project_id: str) -> dict[str, Any]:
        project = self.store.get_project(project_id)
        if project is None:
            raise StudioNotFound(f"项目不存在: {project_id}")
        return project

    def _require_line(self, line_id: str) -> dict[str, Any]:
        line = self.store.get_line(line_id)
        if line is None:
            raise StudioNotFound(f"句子不存在: {line_id}")
        return line

    def _require_role(self, role_id: str) -> dict[str, Any]:
        role = self.store.get_role(role_id)
        if role is None:
            raise StudioNotFound(f"角色不存在: {role_id}")
        return role

    @staticmethod
    def _project_settings(project: dict[str, Any]) -> dict[str, Any]:
        try:
            data = json.loads(project.get("settings_json") or "{}")
            return data if isinstance(data, dict) else {}
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _narrator_role_id(project: dict[str, Any], roles: list[dict[str, Any]]) -> str:
        ids = {str(role["id"]) for role in roles}
        configured = str(
            StudioService._project_settings(project).get("narratorRoleId") or ""
        )
        if configured in ids:
            return configured
        return str(roles[0]["id"]) if roles else ""

    @staticmethod
    def _role_api(role: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": role["id"],
            "projectId": role["project_id"],
            "name": role["name"],
            "alias": role["alias"],
            "color": role["color"],
            "voiceMode": role["voice_mode"],
            "driverId": role["driver_id"],
            "voiceId": role["voice_id"],
            "voiceDescription": role["voice_description"],
            "source": role.get("source") or "user",
            "locked": bool(role.get("locked")),
            "createdAt": role["created_at"],
            "updatedAt": role["updated_at"],
        }

    @staticmethod
    def _line_api(line: dict[str, Any]) -> dict[str, Any]:
        audio_key = str(line.get("audio_key") or "")
        return {
            "id": line["id"],
            "projectId": line["project_id"],
            "idx": int(line["idx"]),
            "kind": line["kind"],
            "text": line["text"],
            "roleId": line.get("role_id"),
            "roleSource": line.get("role_source") or "",
            "params": params_to_api(params_from_storage(line.get("params_json"))),
            "locked": bool(line.get("locked")),
            "status": line["status"],
            "audioKey": audio_key,
            "durationMs": int(line.get("duration_ms") or 0),
            "error": line.get("error") or "",
            "updatedAt": line["updated_at"],
            "audioUrl": f"/api/studio/lines/{line['id']}/audio" if audio_key else None,
        }

    def _project_detail(self, project: dict[str, Any]) -> dict[str, Any]:
        raw_roles = self.store.list_roles(project["id"])
        raw_lines = self.store.list_lines(project["id"])
        return {
            "id": project["id"],
            "title": project["title"],
            "createdAt": project["created_at"],
            "updatedAt": project["updated_at"],
            "narratorRoleId": self._narrator_role_id(project, raw_roles),
            "roles": [self._role_api(role) for role in raw_roles],
            "lines": [self._line_api(line) for line in raw_lines],
        }

    # ── 项目 ────────────────────────────────────────────────────
    def list_projects(self) -> list[dict[str, Any]]:
        return [
            {
                "id": row["id"],
                "title": row["title"],
                "lineCount": int(row.get("line_count") or 0),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in self.store.list_projects()
        ]

    def create_project(self, title: str, text: str) -> dict[str, Any]:
        clean_title = _clean_line(title)[:_PROJECT_TITLE_MAX] or "未命名项目"
        try:
            drafts = split_text(text)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc
        if not drafts:
            raise StudioError("剧本内容为空")
        project_id = uuid.uuid4().hex
        narrator_id = uuid.uuid4().hex
        line_rows: list[dict[str, Any]] = []
        for idx, draft in enumerate(drafts):
            line_rows.append(
                {
                    "id": uuid.uuid4().hex,
                    "project_id": project_id,
                    "idx": idx,
                    "kind": draft["kind"],
                    "text": draft["text"],
                    "role_id": narrator_id if draft["kind"] == "narration" else None,
                    "role_source": "rule" if draft["kind"] == "narration" else "",
                    "params_json": "{}",
                    "status": "pending",
                }
            )
        with self.store.transaction():
            self.store.create_project(
                project_id, clean_title, {"narratorRoleId": narrator_id}
            )
            self.store.create_role(
                {
                    "id": narrator_id,
                    "project_id": project_id,
                    "name": "旁白",
                    "alias": "",
                    "color": _NARRATOR_COLOR,
                    "voice_mode": "preset",
                    "driver_id": "mimo",
                    "voice_id": "冰糖",
                    "voice_description": "",
                    "sample_path": "",
                    "sample_hash": "",
                }
            )
            self.store.create_lines(line_rows)
            self._assign_by_rules(project_id)
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict[str, Any]:
        project = self._require_project(project_id)
        return self._project_detail(project)

    def update_project(self, project_id: str, title: str) -> dict[str, Any]:
        self._require_project(project_id)
        clean_title = _clean_line(title)[:_PROJECT_TITLE_MAX] or "未命名项目"
        self.store.update_project(project_id, {"title": clean_title})
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> None:
        self._require_project(project_id)
        self.store.delete_project(project_id)
        self.samples.drop_candidates_for_project(project_id)
        self._remove_tree_inside(self.studio_dir, os.path.join(self.studio_dir, "exports", project_id))
        self._remove_tree_inside(self.studio_dir, os.path.join(self.studio_dir, "voices", project_id))

    @staticmethod
    def _remove_tree_inside(root: str, target: str) -> None:
        root_abs = os.path.abspath(root)
        target_abs = os.path.abspath(target)
        try:
            if os.path.commonpath([root_abs, target_abs]) != root_abs:
                return
        except ValueError:
            return
        if target_abs != root_abs and os.path.isdir(target_abs):
            shutil.rmtree(target_abs, ignore_errors=True)

    def split_project(self, project_id: str, text: str) -> dict[str, Any]:
        project = self._require_project(project_id)
        try:
            drafts = split_text(text)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc
        if not drafts:
            raise StudioError("剧本内容为空")
        existing = self.store.list_lines(project_id)
        ordered, leftover_locked, delete_ids = plan_split(drafts, existing)
        roles = self.store.list_roles(project_id)
        narrator_id = self._narrator_role_id(project, roles)
        with self.store.transaction():
            if delete_ids:
                self.store.delete_lines(delete_ids)
            final_ids: list[str] = []
            for idx, entry in enumerate(ordered):
                line_id = entry.get("existing_id")
                if line_id:
                    self.store.update_line(str(line_id), {"idx": idx})
                    final_ids.append(str(line_id))
                    continue
                new_id = uuid.uuid4().hex
                role_id = narrator_id if entry["kind"] == "narration" else None
                self.store.create_lines(
                    [
                        {
                            "id": new_id,
                            "project_id": project_id,
                            "idx": idx,
                            "kind": entry["kind"],
                            "text": entry["text"],
                            "role_id": role_id,
                            "role_source": "rule" if entry["kind"] == "narration" and role_id else "",
                            "params_json": "{}",
                            "status": "pending",
                        }
                    ]
                )
                final_ids.append(new_id)
            base_idx = len(final_ids)
            for offset, locked_id in enumerate(leftover_locked):
                self.store.update_line(locked_id, {"idx": base_idx + offset})
                final_ids.append(locked_id)
            self.store.reorder_lines(project_id, final_ids)
            self._assign_by_rules(project_id)
            self.store.touch_project(project_id)
        return self.get_project(project_id)

    # ── 角色 ────────────────────────────────────────────────────
    @staticmethod
    def _validate_role_payload(
        *,
        name: str,
        alias: str,
        color: str,
        voice_mode: str,
        voice_id: str,
        voice_description: str,
        allow_voiceclone: bool,
    ) -> dict[str, Any]:
        clean_name = _clean_line(name)
        if not clean_name:
            raise StudioError("角色名不能为空")
        if len(clean_name) > _ROLE_NAME_MAX:
            raise StudioError(f"角色名不能超过 {_ROLE_NAME_MAX} 字")
        clean_alias = _clean_line(alias)
        if len(clean_alias) > _ROLE_ALIAS_MAX:
            raise StudioError(f"角色别名不能超过 {_ROLE_ALIAS_MAX} 字")
        clean_color = _clean_line(color)
        if clean_color and (len(clean_color) > 16 or not _COLOR_RE.match(clean_color)):
            raise StudioError("角色颜色必须是 #RRGGBB 形式的十六进制色值")
        mode = (voice_mode or "preset").strip()
        if mode not in VOICE_MODES:
            raise StudioError(f"未知音色模式：{mode}")
        if mode == "voiceclone" and not allow_voiceclone:
            raise StudioError("创建角色请先选 preset 或 voicedesign；再通过「生成试音/上传样本」选用后固化为克隆音色")
        clean_voice_id = _clean_line(voice_id)
        if len(clean_voice_id) > _VOICE_ID_MAX:
            raise StudioError(f"voiceId 不能超过 {_VOICE_ID_MAX} 字")
        clean_desc = str(voice_description or "").strip()
        if len(clean_desc) > _VOICE_DESC_MAX:
            raise StudioError(f"音色描述不能超过 {_VOICE_DESC_MAX} 字")
        try:
            validate_role_voice(mode, clean_voice_id, clean_desc)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc
        return {
            "name": clean_name,
            "alias": clean_alias,
            "color": clean_color,
            "voice_mode": mode,
            "voice_id": clean_voice_id,
            "voice_description": clean_desc,
        }

    def _ensure_unique_role_name(
        self, project_id: str, name: str, exclude_role_id: str | None = None
    ) -> None:
        for role in self.store.list_roles(project_id):
            if exclude_role_id and role["id"] == exclude_role_id:
                continue
            if role["name"] == name:
                raise StudioConflict(f"项目中已有同名角色：{name}")

    def create_role(
        self,
        project_id: str,
        *,
        name: str,
        alias: str = "",
        color: str = "",
        voice_mode: str = "preset",
        voice_id: str = "",
        voice_description: str = "",
    ) -> dict[str, Any]:
        self._require_project(project_id)
        payload = self._validate_role_payload(
            name=name,
            alias=alias,
            color=color,
            voice_mode=voice_mode,
            voice_id=voice_id,
            voice_description=voice_description,
            allow_voiceclone=False,
        )
        self._ensure_unique_role_name(project_id, payload["name"])
        roles = self.store.list_roles(project_id)
        if not payload["color"]:
            payload["color"] = _ROLE_PALETTE[len(roles) % len(_ROLE_PALETTE)]
        role_id = uuid.uuid4().hex
        with self.store.transaction():
            created = self.store.create_role(
                {
                    "id": role_id,
                    "project_id": project_id,
                    "driver_id": "mimo",
                    **payload,
                }
            )
            self._assign_by_rules(project_id)
            self.store.touch_project(project_id)
        return self._role_api(created)

    def update_role(self, role_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        role = self._require_role(role_id)
        project = self._require_project(role["project_id"])
        if not changes:
            return self._role_api(role)
        merged = {
            "name": changes.get("name", role["name"]),
            "alias": changes.get("alias", role["alias"]),
            "color": changes.get("color", role["color"]),
            "voice_mode": changes.get("voiceMode", role["voice_mode"]),
            "voice_id": changes.get("voiceId", role["voice_id"]),
            "voice_description": changes.get(
                "voiceDescription", role["voice_description"]
            ),
        }
        payload = self._validate_role_payload(
            **merged,
            allow_voiceclone=True,
        )
        self._ensure_unique_role_name(project["id"], payload["name"], exclude_role_id=role_id)
        if payload["voice_mode"] == "voiceclone" and not (
            role.get("sample_path") and role.get("sample_hash")
        ):
            raise StudioError(
                "voiceclone 角色需要先通过「生成试音/上传样本 → 选用」固化样本"
            )
        updates = dict(payload)
        if payload["voice_mode"] != "voiceclone":
            updates["sample_path"] = ""
            updates["sample_hash"] = ""
        voice_changed = any(
            payload[key] != role[key]
            for key in ("voice_mode", "voice_id", "voice_description")
        )
        names_changed = payload["name"] != role["name"] or payload["alias"] != role["alias"]
        roles = self.store.list_roles(project["id"])
        narrator_id = self._narrator_role_id(project, roles)
        with self.store.transaction():
            updated = self.store.update_role(role_id, updates)
            if voice_changed:
                stale_ids: dict[str, dict[str, Any]] = {}
                for line in self.store.list_lines(project["id"]):
                    bound = line.get("role_id") == role_id or (
                        role_id == narrator_id and line.get("role_id") is None
                    )
                    if bound and line["status"] == "ok":
                        stale_ids[line["id"]] = {"status": "stale", "error": ""}
                if stale_ids:
                    self.store.update_lines_bulk(stale_ids)
            if names_changed:
                self._assign_by_rules(project["id"])
            self.store.touch_project(project["id"])
        return self._role_api(updated or role)

    def delete_role(self, role_id: str) -> None:
        role = self._require_role(role_id)
        project = self._require_project(role["project_id"])
        roles = self.store.list_roles(project["id"])
        narrator_id = self._narrator_role_id(project, roles)
        if role_id == narrator_id:
            raise StudioConflict("旁白角色不可删除")
        affected = [
            line
            for line in self.store.list_lines(project["id"])
            if line.get("role_id") == role_id
        ]
        with self.store.transaction():
            self.store.delete_role(role_id)
            stale: dict[str, dict[str, Any]] = {}
            for line in affected:
                fields: dict[str, Any] = {"role_source": ""}
                if line["status"] == "ok":
                    fields.update({"status": "stale", "error": ""})
                if fields:
                    stale[line["id"]] = fields
            if stale:
                self.store.update_lines_bulk(stale)
            self.store.touch_project(project["id"])
        self.samples.drop_candidates_for_role(role_id)

    # ── 规则分角色（M1 基线）─────────────────────────────────────
    def _role_mentions(
        self, project: dict[str, Any], roles: list[dict[str, Any]]
    ) -> list[tuple[str, list[str]]]:
        narrator_id = self._narrator_role_id(project, roles)
        result: list[tuple[str, list[str]]] = []
        for role in roles:
            if role["id"] == narrator_id:
                continue
            mentions: list[str] = []
            name = _clean_line(role.get("name"))
            if name:
                mentions.append(name)
            raw_alias = str(role.get("alias") or "")
            for part in re.split(r"[,，、;；\s]+", raw_alias):
                alias = part.strip()
                if alias and alias not in mentions:
                    mentions.append(alias)
            if mentions:
                result.append((role["id"], mentions))
        return result

    @staticmethod
    def _last_mention(text: str, candidates: list[tuple[str, list[str]]]) -> str | None:
        best_pos = -1
        best_role: str | None = None
        for role_id, mentions in candidates:
            for mention in mentions:
                pos = text.rfind(mention)
                if pos > best_pos:
                    best_pos = pos
                    best_role = role_id
        return best_role

    def _assign_by_rules(self, project_id: str) -> None:
        """未分配对白行按「最近提到的角色」绑定；锁定行/已分配行不动。"""
        project = self.store.get_project(project_id)
        if project is None:
            return
        roles = self.store.list_roles(project_id)
        candidates = self._role_mentions(project, roles)
        if not candidates:
            return
        lines = self.store.list_lines(project_id)
        last_seen: str | None = None
        updates: dict[str, dict[str, Any]] = {}
        for line in lines:
            text = line.get("text") or ""
            if line["kind"] == "narration":
                mentioned = self._last_mention(text, candidates)
                if mentioned:
                    last_seen = mentioned
                continue
            if (
                not line.get("role_id")
                and not int(line.get("locked") or 0)
                and last_seen
            ):
                new_status = "stale" if line["status"] == "ok" else line["status"]
                updates[line["id"]] = {
                    "role_id": last_seen,
                    "role_source": "rule",
                    "status": new_status,
                    "error": "",
                }
            mentioned = self._last_mention(text, candidates)
            if mentioned:
                last_seen = mentioned
        if updates:
            self.store.update_lines_bulk(updates)

    # ── 行 ──────────────────────────────────────────────────────
    def patch_line(self, line_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        line = self._require_line(line_id)
        project = self._require_project(line["project_id"])
        text = str(line["text"])
        role_id = line.get("role_id")
        params = params_from_storage(line.get("params_json"))
        locked = bool(line.get("locked"))
        text_changed = False
        role_changed = False
        params_changed = False
        locked_changed = False

        if "text" in changes:
            raw_text = changes["text"]
            if not isinstance(raw_text, str):
                raise StudioError("句子文本必须是字符串")
            new_text = raw_text.strip()
            if not new_text:
                raise StudioError("句子文本不能为空")
            if len(new_text) > LINE_TEXT_MAX_LEN:
                raise StudioError(f"句子文本不能超过 {LINE_TEXT_MAX_LEN} 字")
            if new_text != text:
                text = new_text
                text_changed = True

        if "roleId" in changes:
            new_role_id = changes["roleId"]
            if new_role_id is not None:
                new_role_id = str(new_role_id).strip()
                if not new_role_id:
                    raise StudioError("roleId 不能为空字符串")
                role = self.store.get_role(new_role_id)
                if role is None or role.get("project_id") != project["id"]:
                    raise StudioError("角色不存在或不属于当前项目")
            if new_role_id != role_id:
                role_id = new_role_id
                role_changed = True

        if "params" in changes:
            try:
                new_params = normalize_params(changes["params"])
            except ValueError as exc:
                raise StudioError(f"句子参数不合法：{exc}") from exc
            if params_to_storage(new_params) != params_to_storage(params):
                params = new_params
                params_changed = True

        if "locked" in changes:
            new_locked = bool(changes["locked"])
            if new_locked != locked:
                locked = new_locked
                locked_changed = True

        try:
            validate_params_for_text(text, params)
        except ValueError as exc:
            raise StudioError(str(exc)) from exc

        fields: dict[str, Any] = {}
        if text_changed:
            fields["text"] = text
        if role_changed:
            fields["role_id"] = role_id
            fields["role_source"] = "manual" if role_id else ""
        if params_changed:
            fields["params_json"] = json.dumps(
                params_to_storage(params), ensure_ascii=False
            )
        if locked_changed:
            fields["locked"] = 1 if locked else 0
        if text_changed or role_changed or params_changed:
            fields["status"] = "stale" if line.get("audio_key") else "pending"
            fields["error"] = ""
        if fields:
            updated = self.store.update_line(line_id, fields)
            self.store.touch_project(project["id"])
            return self._line_api(updated or line)
        return self._line_api(line)

    def render_line(self, line_id: str, force: bool = False) -> dict[str, Any]:
        updated = self.renderer.render_line(line_id, force=force)
        return self._line_api(updated)

    # ── 生成历史 ────────────────────────────────────────────────
    def _take_api(self, take: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": take["id"],
            "lineId": take["line_id"],
            "cacheKey": take["cache_key"],
            "params": params_to_api(params_from_storage(take.get("params_json"))),
            "selected": bool(take.get("selected")),
            "createdAt": take["created_at"],
            "audioUrl": f"/api/studio/takes/{take['id']}/audio",
        }

    def list_takes(self, line_id: str) -> list[dict[str, Any]]:
        self._require_line(line_id)
        return [self._take_api(take) for take in self.store.list_takes(line_id)]

    def _take_file(self, take: dict[str, Any]) -> str:
        rel = str(take.get("audio_path") or "")
        if not _TAKE_FILE_RE.match(rel):
            raise StudioNotFound("音频文件不存在")
        path = os.path.join(self.cache_dir, rel)
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            raise StudioConflict("该版本音频文件已丢失，请重新生成")
        return path

    def select_take(self, line_id: str, take_id: str) -> dict[str, Any]:
        line = self._require_line(line_id)
        take = self.store.get_take(take_id)
        if take is None or take["line_id"] != line_id:
            raise StudioNotFound(f"生成记录不存在: {take_id}")
        path = self._take_file(take)
        try:
            from studio.pitch_shift import wav_duration_ms

            duration_ms = wav_duration_ms(path)
        except Exception as exc:  # noqa: BLE001
            raise StudioError(f"该版本音频无法解析：{exc}", code="internal") from exc
        with self.store.transaction():
            self.store.mark_take_selected(line_id, take_id)
            updated = self.store.update_line(
                line_id,
                {
                    "status": "ok",
                    "audio_key": take["cache_key"],
                    "duration_ms": duration_ms,
                    "error": "",
                    "params_json": take.get("params_json") or "{}",
                },
            )
            self.store.touch_project(line["project_id"])
        return self._line_api(updated or line)

    def delete_take(self, line_id: str, take_id: str) -> dict[str, Any]:
        line = self._require_line(line_id)
        take = self.store.get_take(take_id)
        if take is None or take["line_id"] != line_id:
            raise StudioNotFound(f"生成记录不存在: {take_id}")
        was_selected = bool(take.get("selected"))
        with self.store.transaction():
            self.store.delete_take(take_id)
            if was_selected:
                remaining = self.store.list_takes(line_id)
                if remaining:
                    # 回退到剩余最新一条
                    fallback = remaining[0]
                    try:
                        from studio.pitch_shift import wav_duration_ms

                        duration_ms = wav_duration_ms(
                            os.path.join(self.cache_dir, str(fallback["audio_path"]))
                        )
                    except Exception:  # noqa: BLE001 - 文件缺失则按未生成处理
                        duration_ms = 0
                    self.store.mark_take_selected(line_id, fallback["id"])
                    updated = self.store.update_line(
                        line_id,
                        {
                            "status": "ok",
                            "audio_key": fallback["cache_key"],
                            "duration_ms": duration_ms,
                            "error": "",
                            "params_json": fallback.get("params_json") or "{}",
                        },
                    )
                else:
                    updated = self.store.update_line(
                        line_id,
                        {
                            "status": "pending",
                            "audio_key": "",
                            "duration_ms": 0,
                            "error": "",
                        },
                    )
            else:
                updated = line
            self.store.touch_project(line["project_id"])
        return self._line_api(updated or line)

    # ── 批量渲染任务（内存任务表 + 后台线程）────────────────────
    def render_project(
        self,
        project_id: str,
        *,
        line_ids: list[str] | None = None,
        stale_only: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        self._require_project(project_id)
        lines = self.store.list_lines(project_id)
        by_id = {str(line["id"]): line for line in lines}
        if line_ids is not None:
            normalized = [str(item) for item in line_ids]
            unknown = [item for item in normalized if item not in by_id]
            if unknown:
                raise StudioError(f"句子不存在或不属于当前项目：{', '.join(unknown[:3])}")
            selected = [by_id[item] for item in normalized]
            targets = [
                line["id"]
                for line in selected
                if not int(line.get("locked") or 0)
            ]
        else:
            targets = []
            for line in lines:
                if int(line.get("locked") or 0):
                    continue
                if stale_only:
                    missing = line["status"] != "ok" or not line.get("audio_key")
                    if not missing:
                        continue
                targets.append(line["id"])
        if not targets:
            raise StudioConflict("没有需要渲染的句子（可能全部已生成或被锁定）")
        job_id = uuid.uuid4().hex
        job = {
            "jobId": job_id,
            "projectId": project_id,
            "status": "queued",
            "total": len(targets),
            "done": 0,
            "failed": 0,
            "currentLineId": "",
            "errors": [],
            "createdAt": _now_text(),
            "cancel_requested": False,
        }
        with self._jobs_lock:
            self._jobs[job_id] = job
            self._prune_jobs_locked()
        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, list(targets), force),
            name=f"studio-render-{job_id[:8]}",
            daemon=True,
        )
        thread.start()
        return {"jobId": job_id, "total": len(targets)}

    def _prune_jobs_locked(self) -> None:
        if len(self._jobs) <= _JOB_HISTORY_LIMIT:
            return
        for job_id in list(self._jobs.keys()):
            if len(self._jobs) <= _JOB_HISTORY_LIMIT:
                break
            if self._jobs[job_id]["status"] in _ACTIVE_JOB_STATES:
                continue
            self._jobs.pop(job_id, None)

    def _run_job(self, job_id: str, targets: list[str], force: bool) -> None:
        with self._jobs_lock:
            if job_id in self._jobs:
                self._jobs[job_id]["status"] = "running"
        done = 0
        failed = 0
        errors: list[dict[str, str]] = []
        project_id = ""
        cancelled = False
        for line_id in targets:
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    if job.get("cancel_requested"):
                        cancelled = True
                        break
                    job["currentLineId"] = line_id
                    project_id = job["projectId"]
            try:
                self.renderer.render_line(line_id, force=force)
                done += 1
            except Exception as exc:  # noqa: BLE001 - 汇总到任务错误，不中断后续行
                failed += 1
                message = getattr(exc, "message", None) or f"{type(exc).__name__}: {exc}"
                errors.append({"lineId": line_id, "error": str(message)[:500]})
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["done"] = done
                    job["failed"] = failed
                    job["errors"] = list(errors)
                    job["currentLineId"] = ""
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["currentLineId"] = ""
                if cancelled or job.get("cancel_requested"):
                    job["status"] = "cancelled"
                elif failed == 0:
                    job["status"] = "done"
                elif done == 0:
                    job["status"] = "failed"
                else:
                    job["status"] = "part"
        if project_id:
            try:
                self.store.touch_project(project_id)
            except Exception:  # noqa: BLE001 - 任务收尾失败不影响状态汇总
                pass

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise StudioNotFound(f"任务不存在: {job_id}")
            return {
                "jobId": job["jobId"],
                "projectId": job["projectId"],
                "status": job["status"],
                "total": job["total"],
                "done": job["done"],
                "failed": job["failed"],
                "currentLineId": job["currentLineId"],
                "errors": list(job["errors"]),
                "createdAt": job["createdAt"],
            }

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise StudioNotFound(f"任务不存在: {job_id}")
            if job["status"] in _ACTIVE_JOB_STATES:
                job["cancel_requested"] = True
        return self.get_job(job_id)

    # ── LLM 标注（M2）───────────────────────────────────────────
    def label_project(
        self, project_id: str, line_ids: list[str] | None = None
    ) -> dict[str, Any]:
        result = self.labeler.label_project(project_id, line_ids)
        return {
            "updated": int(result.get("updated") or 0),
            "createdRoles": [
                self._role_api(role) for role in result.get("created_roles") or []
            ],
            "failed": list(result.get("failed") or []),
            "skippedLocked": int(result.get("skipped_locked") or 0),
        }

    # ── 角色音色样本（M2）────────────────────────────────────────
    def _samples_response(
        self, role_id: str, samples: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "roleId": role_id,
            "samples": [
                {
                    "sampleId": item["sampleId"],
                    "audioUrl": f"/api/studio/samples/{item['sampleId']}/audio",
                    "durationMs": int(item["durationMs"]),
                }
                for item in samples
            ],
        }

    def generate_role_samples(
        self, role_id: str, *, count: int = 3, text: str = ""
    ) -> dict[str, Any]:
        role = self._require_role(role_id)
        created = self.samples.generate_design_samples(role, count=count, text=text)
        return self._samples_response(role_id, created)

    def upload_role_sample(
        self, role_id: str, *, data_base64: str, filename: str = ""
    ) -> dict[str, Any]:
        role = self._require_role(role_id)
        created = self.samples.upload_sample(
            role, data_base64=data_base64, filename=filename
        )
        return {
            "sampleId": created["sampleId"],
            "audioUrl": f"/api/studio/samples/{created['sampleId']}/audio",
            "durationMs": int(created["durationMs"]),
        }

    def select_role_sample(self, role_id: str, sample_id: str) -> dict[str, Any]:
        role = self._require_role(role_id)
        project = self._require_project(role["project_id"])
        raw, _duration_ms = self.samples.read_candidate_for_select(role, sample_id)
        rel_path, digest = self.samples.write_final_sample(
            project["id"], role_id, raw
        )
        roles = self.store.list_roles(project["id"])
        narrator_id = self._narrator_role_id(project, roles)
        with self.store.transaction():
            updated = self.store.update_role(
                role_id,
                {
                    "voice_mode": "voiceclone",
                    "voice_id": role_id,
                    "sample_path": rel_path,
                    "sample_hash": digest,
                },
            )
            stale: dict[str, dict[str, Any]] = {}
            for line in self.store.list_lines(project["id"]):
                bound = line.get("role_id") == role_id or (
                    role_id == narrator_id and line.get("role_id") is None
                )
                if bound and line["status"] == "ok":
                    stale[line["id"]] = {"status": "stale", "error": ""}
            if stale:
                self.store.update_lines_bulk(stale)
            self.store.touch_project(project["id"])
        self.samples.remove_candidate(sample_id)
        return self._role_api(updated or role)

    def sample_audio_path(self, sample_id: str) -> str:
        return self.samples.candidate_audio_path(sample_id)

    # ── 导出字幕 / 缓存清理（M2）─────────────────────────────────
    def export_srt(self, export_id: str) -> tuple[str, str]:
        from studio.exporter import build_srt

        row = self.store.get_export(export_id)
        if row is None:
            raise StudioNotFound(f"导出记录不存在: {export_id}")
        try:
            timeline = json.loads(row.get("timeline_json") or "{}")
            if not isinstance(timeline, dict):
                raise ValueError("timeline not dict")
        except (TypeError, ValueError) as exc:
            raise StudioError("导出时间轴数据损坏", code="internal") from exc
        content = build_srt(timeline)
        fmt = str(row.get("format") or "mp3")
        return f"{export_id}.{fmt}.srt", content

    def clear_cache(self) -> dict[str, Any]:
        root = os.path.abspath(self.cache_dir)
        before_files = 0
        before_bytes = 0
        try:
            for name in os.listdir(root):
                path = os.path.join(root, name)
                if os.path.isfile(path):
                    before_files += 1
                    try:
                        before_bytes += os.path.getsize(path)
                    except OSError:
                        pass
        except OSError:
            pass
        self.cache.clear_cache()
        after_files = 0
        after_bytes = 0
        try:
            for name in os.listdir(root):
                path = os.path.join(root, name)
                if os.path.isfile(path):
                    after_files += 1
                    try:
                        after_bytes += os.path.getsize(path)
                    except OSError:
                        pass
        except OSError:
            pass
        return {
            "removedFiles": max(0, before_files - after_files),
            "freedBytes": max(0, before_bytes - after_bytes),
        }

    # ── 导出 ────────────────────────────────────────────────────
    def export_project(
        self, project_id: str, fmt: str = "mp3", auto_render: bool = True
    ) -> dict[str, Any]:
        result = self.exporter.export_project(project_id, fmt=fmt, auto_render=auto_render)
        row = result["export"]
        timeline = result["timeline"]
        export_id = row["id"]
        return {
            "exportId": export_id,
            "projectId": project_id,
            "format": row["format"],
            "fileName": f"{export_id}.{row['format']}",
            "downloadUrl": f"/api/studio/exports/{export_id}/download",
            "srtUrl": f"/api/studio/exports/{export_id}/srt",
            "durationMs": timeline["durationMs"],
            "lineCount": len(timeline["lines"]),
            "createdAt": row["created_at"],
            "timeline": timeline,
        }

    def export_file(self, export_id: str) -> tuple[str, str, str]:
        return self.exporter.export_file(export_id)

    def get_export_file(self, export_id: str) -> tuple[str, str, str]:
        """``export_file`` 的别名（服务层调用方/测试命名）。"""
        return self.exporter.export_file(export_id)

    # ── 音频读取 / 静态词表 ─────────────────────────────────────
    def line_audio_path(self, line_id: str) -> str:
        line = self._require_line(line_id)
        audio_key = str(line.get("audio_key") or "")
        if not audio_key or not _AUDIO_KEY_RE.match(audio_key):
            raise StudioNotFound("该句尚未生成音频")
        path = os.path.join(self.cache_dir, f"{audio_key}.wav")
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            raise StudioNotFound("音频文件不存在（可能已被清理），请重新生成")
        return path

    def take_audio_path(self, take_id: str) -> str:
        take = self.store.get_take(take_id)
        if take is None:
            raise StudioNotFound(f"生成记录不存在: {take_id}")
        return self._take_file(take)

    @staticmethod
    def emotion_tags() -> dict[str, Any]:
        return {"groups": emotion_tag_groups()}


def _now_text() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
