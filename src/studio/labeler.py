# -*- coding: utf-8 -*-
"""Studio M2：LLM 分角色与情绪标注（``labeler.py``）。

复用项目既有的 ``make_llm_caller(settings)``（llm_mode/llm_endpoint/llm_api_key/
llm_model，支持 cloud/ollama）；一次请求 ≤40 句，返回严格 JSON 数组：
``[{"id","role","emotion","confidence"}]``。

保护规则（人工优先）：
- ``locked=1`` 的行不发送给 LLM、不修改；
- 行的 ``role_source='manual'`` 时，LLM 不得改角色（仍可更新情绪标签）；
- 旁白/叙述行不改角色，仅更新情绪；
- 首次/每次标注前先全部调用与校验完成，再在一个事务里统一写入（失败不落半截结果）。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Callable

from studio.errors import StudioError, StudioProviderError
from studio.params import (
    TAG_MAX,
    TAG_MAX_LEN,
    _clean_text,
    emotion_tag_groups,
    normalize_params,
    params_from_storage,
    params_to_storage,
)

BATCH_SIZE = 40
_MAX_ROLE_NAME = 40
_MAX_GUIDE_CONTEXT = 60
_ROLE_PALETTE = (
    "#5b8def",
    "#e07a5f",
    "#3d9970",
    "#b07d62",
    "#9b5de5",
    "#d97706",
    "#2a9d8f",
    "#c2410c",
    "#2563eb",
    "#be123c",
)

_SYSTEM_PROMPT = """你是中文配音剧本标注助手。请根据角色表和上下文，为每个句子标注说话角色与情绪标签。

只输出严格 JSON 数组，不要 Markdown 代码块、不要解释。每个元素：
{"id": "<句子id>", "role": "<角色名或空字符串>", "emotion": ["情绪标签"], "confidence": 0.0}

规则：
1. id 必须来自输入 lines 的 id，不能新增或改写。
2. role：优先使用角色表中的规范名（别名请归并为规范名）；旁白/叙述句可填「旁白」；无法确定填 ""。
3. emotion：0–3 个标签，优先从给定情绪词表选择；也可用简短自定义词（≤8 字）。不确定时返回 []。
4. confidence：0.0–1.0 之间的小数。
5. 只依据给定文本与上下文，不要编造剧情。"""


def _known_emotion_tags() -> list[str]:
    result: list[str] = []
    for group in emotion_tag_groups():
        for tag in group.get("tags") or []:
            if tag not in result:
                result.append(tag)
    return result


def _clean_emotion_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    items: list[Any]
    if isinstance(raw, str):
        for sep in ("，", ",", "、", ";", "；"):
            raw = raw.replace(sep, " ")
        items = raw.split()
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []
    tags: list[str] = []
    for item in items:
        tag = _clean_text(item)
        if not tag:
            continue
        if len(tag) > TAG_MAX_LEN:
            tag = tag[:TAG_MAX_LEN]
        if tag not in tags:
            tags.append(tag)
        if len(tags) >= TAG_MAX:
            break
    return tags


def _parse_llm_payload(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for key in ("items", "lines", "results", "data"):
            value = raw.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    raise StudioProviderError("LLM 标注返回格式不是 JSON 数组，未写入任何结果")


class StudioLabeler:
    def __init__(
        self,
        store: Any,
        get_setting: Callable[[str, str], str],
        caller_factory: Callable[[dict[str, str]], Callable] | None = None,
        timeout_sec: float = 120.0,
    ) -> None:
        self.store = store
        self._get_setting = get_setting or (lambda _key, default="": default)
        self._caller_factory = caller_factory
        self._caller: Callable | None = None
        self._timeout_sec = timeout_sec

    # ── LLM 调用准备 ───────────────────────────────────────────────
    def _get_caller(self) -> Callable:
        if self._caller is not None:
            return self._caller
        if self._caller_factory is not None:
            self._caller = self._caller_factory(
                {
                    "llm_mode": self._get_setting("llm_mode", "cloud"),
                    "llm_endpoint": self._get_setting("llm_endpoint", ""),
                    "llm_api_key": self._get_setting("llm_api_key", ""),
                    "llm_model": self._get_setting("llm_model", ""),
                }
            )
            return self._caller
        from analysis_pipeline.analyzer import make_llm_caller

        settings = {
            "llm_mode": (self._get_setting("llm_mode", "cloud") or "cloud").strip(),
            "llm_endpoint": self._get_setting("llm_endpoint", "").strip(),
            "llm_api_key": self._get_setting("llm_api_key", ""),
            "llm_model": self._get_setting("llm_model", "").strip(),
        }
        if settings["llm_mode"] == "cloud" and (
            not settings["llm_endpoint"] or not settings["llm_api_key"]
        ):
            raise StudioError(
                "未配置云端 LLM（llm_endpoint / llm_api_key），无法进行 AI 标注；"
                "请先在设置中配置 LLM，或改用 ollama 模式"
            )
        self._caller = make_llm_caller(settings)
        return self._caller

    def _build_messages(
        self,
        roles: list[dict[str, Any]],
        batch: list[dict[str, Any]],
        lines: list[dict[str, Any]],
    ) -> tuple[list[dict[str, str]], str]:
        position = {str(line["id"]): index for index, line in enumerate(lines)}
        role_payload = []
        role_name_by_id = {str(role["id"]): role["name"] for role in roles}
        for role in roles:
            role_payload.append(
                {
                    "name": role["name"],
                    "aliases": _split_aliases(role.get("alias") or ""),
                    "voiceMode": role.get("voice_mode") or "preset",
                    "description": (role.get("voice_description") or "")[:120],
                }
            )
        line_payload = []
        for line in batch:
            index = position.get(str(line["id"]), 0)
            before = ""
            after = ""
            if index > 0:
                before = (lines[index - 1].get("text") or "")[-_MAX_GUIDE_CONTEXT:]
            if index + 1 < len(lines):
                after = (lines[index + 1].get("text") or "")[:_MAX_GUIDE_CONTEXT]
            line_payload.append(
                {
                    "id": line["id"],
                    "kind": line.get("kind") or "narration",
                    "text": line.get("text") or "",
                    "currentRole": role_name_by_id.get(str(line.get("role_id") or ""), ""),
                    "contextBefore": before,
                    "contextAfter": after,
                }
            )
        user_payload = {
            "roles": role_payload,
            "emotionTags": _known_emotion_tags(),
            "lines": line_payload,
        }
        messages = [
            {
                "role": "user",
                "content": json.dumps(user_payload, ensure_ascii=False),
            }
        ]
        return messages, _SYSTEM_PROMPT

    # ── 主入口 ─────────────────────────────────────────────────────
    def label_project(
        self, project_id: str, line_ids: list[str] | None = None
    ) -> dict[str, Any]:
        project = self.store.get_project(project_id)
        if project is None:
            from studio.errors import StudioNotFound

            raise StudioNotFound(f"项目不存在: {project_id}")
        lines = self.store.list_lines(project_id)
        line_by_id = {str(line["id"]): line for line in lines}
        failed: list[dict[str, str]] = []
        requested_unknown = False

        if line_ids is not None:
            if not isinstance(line_ids, list) or not line_ids:
                raise StudioError("lineIds 不能为空数组")
            scope: list[dict[str, Any]] = []
            seen: set[str] = set()
            for raw_id in line_ids:
                line_id = str(raw_id)
                line = line_by_id.get(line_id)
                if line is None:
                    requested_unknown = True
                    failed.append(
                        {"lineId": line_id, "reason": "句子不存在或不属于当前项目"}
                    )
                    continue
                if line_id in seen:
                    continue
                seen.add(line_id)
                scope.append(line)
        else:
            scope = list(lines)

        protected: list[str] = []
        candidates: list[dict[str, Any]] = []
        for line in scope:
            if int(line.get("locked") or 0):
                protected.append(str(line["id"]))
                continue
            candidates.append(line)
        if not candidates:
            if requested_unknown and not scope:
                return {"updated": 0, "createdRoles": [], "failed": failed}
            raise StudioError("没有可标注的句子（可能全部已锁定）")

        base_roles = self.store.list_roles(project_id)
        roles: list[dict[str, Any]] = list(base_roles)
        planned_new_roles: dict[str, dict[str, Any]] = {}
        planned_updates: dict[str, dict[str, Any]] = {}
        updated_ids: set[str] = set()
        caller = self._get_caller()

        role_by_key: dict[str, dict[str, Any]] = {}
        for role in roles:
            role_by_key[_role_key(role["name"])] = role
            for alias in _split_aliases(role.get("alias") or ""):
                role_by_key.setdefault(_role_key(alias), role)

        def resolve_role(raw_name: str) -> dict[str, Any] | None:
            name = _clean_text(raw_name)[:_MAX_ROLE_NAME]
            if not name:
                return None
            key = _role_key(name)
            existing = role_by_key.get(key)
            if existing is not None:
                return existing
            planned = planned_new_roles.get(key)
            if planned is not None:
                return planned
            if len(roles) + len(planned_new_roles) >= 32:
                return None
            color = _ROLE_PALETTE[
                (len(base_roles) + len(planned_new_roles)) % len(_ROLE_PALETTE)
            ]
            role = {
                "id": uuid.uuid4().hex,
                "project_id": project_id,
                "name": name,
                "alias": "",
                "color": color,
                "voice_mode": "preset",
                "driver_id": "mimo",
                "voice_id": "冰糖",
                "voice_description": "",
                "sample_path": "",
                "sample_hash": "",
                "source": "llm",
                "locked": 0,
            }
            planned_new_roles[key] = role
            role_by_key[key] = role
            roles.append(role)
            return role

        for start in range(0, len(candidates), BATCH_SIZE):
            batch = candidates[start : start + BATCH_SIZE]
            messages, system_prompt = self._build_messages(roles, batch, lines)
            try:
                raw = caller(
                    messages,
                    system_prompt=system_prompt,
                    timeout_sec=self._timeout_sec,
                )
            except StudioError:
                raise
            except Exception as exc:  # noqa: BLE001 - 外部调用错误统一 502 语义
                raise StudioProviderError(f"LLM 标注调用失败：{exc}") from exc
            if raw is None:
                raise StudioProviderError("LLM 标注失败：返回无法解析的 JSON")
            items = _parse_llm_payload(raw)
            batch_by_id = {str(line["id"]): line for line in batch}
            handled: set[str] = set()
            for item in items:
                line_id = str(item.get("id") or "").strip()
                line = batch_by_id.get(line_id)
                if line is None or line_id in handled:
                    continue
                handled.add(line_id)
                raw_role = item.get("role")
                if raw_role is not None and not isinstance(raw_role, str):
                    failed.append({"lineId": line_id, "reason": "role 字段不是字符串"})
                    raw_role = ""
                new_role = resolve_role(raw_role or "")
                raw_emotion = item.get("emotion")
                new_tags = _clean_emotion_tags(raw_emotion)
                line_kind = line.get("kind") or "narration"
                role_source = str(line.get("role_source") or "")
                old_role_id = line.get("role_id")

                fields: dict[str, Any] = {}
                role_changed = False
                if (
                    new_role is not None
                    and line_kind != "narration"
                    and role_source != "manual"
                    and old_role_id != new_role["id"]
                ):
                    fields["role_id"] = new_role["id"]
                    fields["role_source"] = "llm"
                    role_changed = True
                elif (
                    new_role is not None
                    and line_kind != "narration"
                    and role_source != "manual"
                    and role_source not in ("rule", "llm", "manual")
                ):
                    fields["role_source"] = "llm"

                params = params_from_storage(line.get("params_json"))
                tags_changed = bool(new_tags) and new_tags != list(params.emotion.tags)
                if tags_changed:
                    updated_params = normalize_params(
                        params.model_dump(mode="json") | {
                            "emotion": {
                                **params.emotion.model_dump(mode="json"),
                                "tags": new_tags,
                            }
                        }
                    )
                    fields["params_json"] = json.dumps(
                        params_to_storage(updated_params), ensure_ascii=False
                    )

                if not fields:
                    continue
                if role_changed or tags_changed:
                    if line.get("audio_key") and line.get("status") == "ok":
                        fields["status"] = "stale"
                        fields["error"] = ""
                    updated_ids.add(line_id)
                    planned_updates[line_id] = fields

            # LLM 未返回的句子保持原样；未知 id 按设计丢弃。

        # 统一在事务内落库（此前的失败不会写任何行）
        if planned_new_roles or planned_updates:
            with self.store.transaction():
                for role in planned_new_roles.values():
                    self.store.create_role(role)
                if planned_updates:
                    self.store.update_lines_bulk(planned_updates)
                if planned_new_roles or planned_updates:
                    self.store.touch_project(project_id)
        created_roles = []
        for role in planned_new_roles.values():
            stored = self.store.get_role(role["id"])
            if stored is not None:
                created_roles.append(stored)
        return {
            "updated": len(updated_ids),
            "created_roles": created_roles,
            "failed": failed,
            "skipped_locked": len(protected),
        }


def _role_key(name: Any) -> str:
    return _clean_text(name).casefold()


def _split_aliases(raw: Any) -> list[str]:
    text = str(raw or "")
    for sep in ("，", "、", ";", "；", "\n"):
        text = text.replace(sep, ",")
    return [part.strip() for part in text.split(",") if part.strip()]
