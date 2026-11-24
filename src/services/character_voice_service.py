# -*- coding: utf-8 -*-
"""角色 / 人工纠错 / 音色分配服务（P3-04）。

三条硬规则（对应契约 §4）：

1. **自动分配只填空**：``auto_assign_missing`` 只处理 ``voice_id`` 为空的角色，
   人工配置过的音色一律不动；
2. **人工重分配是独立操作**：``assign_speaker`` 走 ManualOverrideService（事务 +
   人工修订号），与自动归属互不覆盖；
3. **改名不丢声音**：音色随 ``character_id`` 走，改名时迁移 ``voice_map`` 的
   speaker_name，``voice_id/driver/voice_params`` 不变。

写入前一律先校验（书存在、角色属于该书、驱动已注册、音色非空），校验失败**一个字段
都不写**；音色名允许超出内置列表（edge-tts 的可用音色远多于仓库内置的中文子集）。
"""
from __future__ import annotations

from typing import Any, Callable

MAX_VOICE_ID_LENGTH = 200


class CharacterVoiceError(ValueError):
    """请求不合法（路由映射 400）。"""


class CharacterNotFoundError(LookupError):
    """角色/书籍不存在（路由映射 404）。"""


class CharacterConflictError(RuntimeError):
    """改名冲突（路由映射 409）。"""


class CharacterVoiceService:
    """角色与音色的唯一写入入口。

    Args:
        store: ``CharacterStore``。
        driver_manager: 提供 ``get_driver(id)`` 与驱动音色表。
        repo_factory: ``() -> AnalysisRepository``（人工覆盖、改名冲突检查）。
        playback: 播放会话（改音色后停播；可为 None）。
        current_driver_id: ``() -> str``（当前 TTS 驱动）。
        emit: ``(event, data)`` 事件发布器（端点传 hub.publish）。
    """

    def __init__(
        self,
        store: Any,
        driver_manager: Any,
        repo_factory: Callable[[], Any],
        playback: Any = None,
        current_driver_id: Callable[[], str] | None = None,
        emit: Callable[[str, Any], None] | None = None,
        invalidate_plan: Callable[[str], Any] | None = None,
    ) -> None:
        self._store = store
        self._driver_manager = driver_manager
        self._repo_factory = repo_factory
        self._playback = playback
        self._current_driver_id = current_driver_id
        self._emit = emit or (lambda event, data=None: None)
        self._invalidate = invalidate_plan or (lambda reason="": {"rebuilt": False})

    # ── 读 ────────────────────────────────────────────────────────
    def list_characters(self, book_id: str) -> list[dict]:
        """角色列表 + 别名（P4-06）；别名只读，不参与音色决定。"""
        self._require_book(book_id)
        characters = self._store.get_characters(book_id)
        aliases: dict[int, list[str]] = {}
        try:
            repo = self._repo_factory()
        except Exception:  # noqa: BLE001 - 没有分析库时退化为无别名
            repo = None
        if repo is not None:
            try:
                for row in repo.list_aliases(book_id):
                    aliases.setdefault(int(row["character_id"]), []).append(
                        str(row["alias"])
                    )
            finally:
                repo.close()
        return [
            {**row, "aliases": aliases.get(int(row["id"]), [])}
            for row in characters
        ]

    # ── 音色 ──────────────────────────────────────────────────────
    def update_voice(
        self,
        book_id: str,
        character_id: int,
        driver_id: str,
        voice_id: str,
        voice_params: dict | None = None,
    ) -> dict:
        """人工指定音色：先整体校验，再写 characters + voice_map。"""
        self._require_book(book_id)
        character = self._require_character(book_id, character_id)
        driver = self._require_driver(driver_id)
        voice = (voice_id or "").strip()
        if not voice:
            raise CharacterVoiceError("voiceId 不能为空")
        if len(voice) > MAX_VOICE_ID_LENGTH:
            raise CharacterVoiceError("voiceId 过长")
        if voice_params is not None and not isinstance(voice_params, dict):
            raise CharacterVoiceError("voiceParams 必须是对象")

        speaker = character.get("canonical_name") or character.get("name") or ""
        self._store.update_character_voice(
            book_id, speaker, voice, driver.id, voice_params
        )
        self._stop_playback_if_needed(book_id)
        updated = self._require_character(book_id, character_id)
        self._emit("characters_updated", {"bookId": book_id})
        self._emit("playback_plan_invalidated",
                   {"reason": "character_voice_changed", "keys": [f"character:{character_id}"]})
        self._safe_invalidate(f"character_voice:{character_id}")
        return updated

    def rename_character(self, book_id: str, character_id: int, new_name: str) -> dict:
        """改名：保留 ``character_id`` 上的音色，只迁移显示名与 voice_map 键。"""
        self._require_book(book_id)
        character = self._require_character(book_id, character_id)
        name = (new_name or "").strip()
        if not name:
            raise CharacterVoiceError("角色名不能为空")
        clash = [
            row for row in self._store.get_characters(book_id)
            if row["id"] != character_id
            and name in {row.get("name"), row.get("canonical_name")}
        ]
        if clash:
            raise CharacterConflictError(f"同书已有同名角色：{name}")

        before = {
            "voiceId": character.get("voice_id") or "",
            "driver": character.get("driver") or "",
            "voiceParams": character.get("voice_params"),
        }
        if not self._store.rename_character(book_id, character_id, name):
            raise CharacterNotFoundError(f"角色不存在: {character_id}")
        updated = self._require_character(book_id, character_id)
        if (updated.get("voice_id") or "") != before["voiceId"]:
            # 音色绑定失效属实现缺陷，直接报错而不是静默继续
            raise CharacterConflictError("改名后音色绑定丢失，请检查 voice_map 迁移")
        self._emit("characters_updated", {"bookId": book_id})
        return updated

    def auto_assign_missing(self, book_id: str) -> dict[str, Any]:
        """自动配音：**只填空**，绝不改动已有（人工）音色。"""
        self._require_book(book_id)
        driver = self._resolve_current_driver()
        voices = driver.get_voices() if hasattr(driver, "get_voices") else []
        characters = self._store.get_characters(book_id)
        used = {row.get("voice_id") for row in characters if row.get("voice_id")}
        assigned: list[dict] = []
        for row in characters:
            if row.get("voice_id"):
                continue
            profile = _as_profile(row)
            driver_id, voice_id, params = _assign_voice(profile, voices, used, driver.id)
            if not voice_id:
                continue
            self._store.update_character_voice(
                book_id,
                row.get("canonical_name") or row.get("name") or "",
                voice_id,
                driver_id,
                params,
            )
            used.add(voice_id)
            assigned.append({"characterId": row["id"], "voiceId": voice_id})
        if assigned:
            self._emit("characters_updated", {"bookId": book_id})
            self._safe_invalidate(f"auto_voice:{len(assigned)}")
        return {"assigned": assigned, "skipped": len(characters) - len(assigned)}

    # ── 人工归属 ──────────────────────────────────────────────────
    def assign_speaker(
        self,
        book_id: str,
        segment_id: str,
        mode: str,
        character_id: int | None = None,
        name: str | None = None,
    ) -> dict:
        """人工指定对白归属：character（已有）/ new（新建）/ clear（清除覆盖）。"""
        self._require_book(book_id)
        from services.manual_overrides import ManualOverrideError, ManualOverrideService

        repo = self._repo_factory()
        try:
            service = ManualOverrideService(repo)
            if mode == "clear":
                result = service.clear_speaker(book_id, segment_id)
            elif mode == "character":
                if character_id is None:
                    raise CharacterVoiceError("缺少 characterId")
                result = service.set_speaker(book_id, segment_id, character_id)
            elif mode == "new":
                target = (name or "").strip()
                if not target:
                    raise CharacterVoiceError("角色名不能为空")
                # 先确认分段存在：否则先建角色后写归属会留下孤儿角色
                if repo.resolve_segment(book_id, segment_id) is None:
                    raise CharacterNotFoundError(f"找不到对白分段：{segment_id}")
                new_id = repo.get_or_create_character(
                    book_id, target, canonical_name=target
                )
                result = service.set_speaker(book_id, segment_id, new_id)
            else:
                raise CharacterVoiceError(f"未知 mode: {mode}")
        except ManualOverrideError as exc:
            raise CharacterNotFoundError(str(exc)) from exc
        finally:
            repo.close()

        self._emit("characters_updated", {"bookId": book_id})
        self._emit("chapters_changed", {"bookId": book_id})
        # 人工归属会改变某句用的音色 → 同章音频计划必须重建
        self._safe_invalidate("manual_attribution")
        return result

    # ── 校验与工具 ────────────────────────────────────────────────
    def _require_book(self, book_id: str) -> dict:
        row = self._store.get_book(book_id)
        if row is None:
            raise CharacterNotFoundError(f"书籍不存在: {book_id}")
        return row

    def _require_character(self, book_id: str, character_id: int) -> dict:
        for row in self._store.get_characters(book_id):
            if row.get("id") == character_id:
                return row
        raise CharacterNotFoundError(f"角色不存在: {character_id}")

    def _require_driver(self, driver_id: str):
        driver = self._driver_manager.get_driver((driver_id or "").strip())
        if driver is None:
            raise CharacterVoiceError(f"未知 TTS 驱动: {driver_id}")
        return driver

    def _resolve_current_driver(self):
        if self._current_driver_id is not None:
            current = self._current_driver_id()
            driver = self._driver_manager.get_driver(current)
            if driver is not None:
                return driver
        driver = self._driver_manager.get_current_driver()
        if driver is None:
            raise CharacterVoiceError("没有可用的 TTS 驱动")
        return driver

    def _safe_invalidate(self, reason: str) -> None:
        try:
            self._invalidate(reason)
        except Exception:  # noqa: BLE001 - 计划重建失败不影响已写入的角色/音色
            pass

    def _stop_playback_if_needed(self, book_id: str) -> None:
        session = self._playback
        if session is not None and getattr(session, "is_playing", False)                 and getattr(session, "book_id", "") == book_id:
            session.stop()


def _as_profile(row: dict):
    from character_engine.llm_analyzer import CharacterProfile

    return CharacterProfile(
        name=row.get("name") or "",
        gender=row.get("gender") or "未知",
        age_group=row.get("age_group") or "未知",
        role_type=row.get("role_type") or "未知",
        personality=list(row.get("personality") or []),
        speaking_style=row.get("speaking_style") or "",
        summary=row.get("summary") or "",
    )


def _assign_voice(profile, voices, used, driver_id):
    from character_engine.voice_mapper import assign_voice

    return assign_voice(profile, voices, used, driver_id)
