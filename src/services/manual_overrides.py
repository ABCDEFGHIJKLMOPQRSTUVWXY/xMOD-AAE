# -*- coding: utf-8 -*-
"""人工覆盖服务（P1-04）。

人工选择必须和 AI 结果分开存：

- 覆盖行写在 manual_overrides，带自己的修订号；AI 结果再怎么重跑，覆盖行不变。
- 覆盖时会记下覆盖前的值（previous_json），清除覆盖就能恢复「当前有效 AI 结果」，
  而不是把这一段永久变成无人归属。
- 每次变更递增 books.manual_revision；在途分析的输入指纹里带上这个号，
  人工一改，旧结果就自动过期。
"""
from __future__ import annotations

import hashlib
import json

from storage.repository import AnalysisRepository


class ManualOverrideError(ValueError):
    """非法的人工覆盖请求（跨书角色、目标不存在等）。"""


class ManualOverrideService:
    def __init__(self, repo: AnalysisRepository):
        self.repo = repo

    # ── 归属 ───────────────────────────────────────────────────────
    def set_speaker(
        self,
        book_id: str,
        segment_id: str,
        character_id: int | None,
        source: str = "ui",
    ) -> dict:
        row = self.repo.resolve_segment(book_id, segment_id)
        if row is None:
            raise ManualOverrideError(f"找不到对白分段：{segment_id}")
        if character_id is not None:
            character = self.repo.get_character(character_id)
            if character is None:
                raise ManualOverrideError(f"角色不存在：{character_id}")
            if character["book_id"] != book_id:
                raise ManualOverrideError(
                    f"跨书角色引用被拒绝：{character_id} 属于 {character['book_id']}"
                )
        previous = {
            "speaker_id": row["speaker_id"],
            "speaker_source": row["speaker_source"] or "",
        }
        with self.repo.transaction():
            revision = self.repo.bump_manual_revision(book_id)
            self.repo.update_segment_attribution(
                row["id"], character_id, source="manual"
            )
            self.repo.save_manual_override(
                book_id,
                self.repo.SEGMENT_SPEAKER,
                segment_id,
                {"character_id": character_id},
                previous,
                revision,
                source,
            )
        return {
            "segment_id": segment_id,
            "character_id": character_id,
            "revision": revision,
            "previous": previous,
        }

    def clear_speaker(self, book_id: str, segment_id: str) -> dict:
        override = self.repo.get_manual_override(
            book_id, self.repo.SEGMENT_SPEAKER, segment_id
        )
        row = self.repo.resolve_segment(book_id, segment_id)
        if row is None:
            raise ManualOverrideError(f"找不到对白分段：{segment_id}")
        previous = {}
        if override is not None and override.get("previous_json"):
            previous = json.loads(override["previous_json"])
        with self.repo.transaction():
            revision = self.repo.bump_manual_revision(book_id)
            self.repo.update_segment_attribution(
                row["id"],
                previous.get("speaker_id"),
                source=previous.get("speaker_source", ""),
            )
            self.repo.delete_manual_override(
                book_id, self.repo.SEGMENT_SPEAKER, segment_id
            )
        return {
            "segment_id": segment_id,
            "restored": previous,
            "revision": revision,
            "had_override": override is not None,
        }

    def get_speaker_override(self, book_id: str, segment_id: str) -> dict | None:
        return self.repo.get_manual_override(
            book_id, self.repo.SEGMENT_SPEAKER, segment_id
        )

    def list_overrides(self, book_id: str) -> list[dict]:
        return self.repo.list_manual_overrides(book_id)

    # ── 分析输入指纹 ───────────────────────────────────────────────
    def input_fingerprint(self, book_id: str) -> str:
        """人工侧输入指纹：修订号 + 全部覆盖内容。

        在途分析用这个指纹判断「人工是否改过」；改过就必须标记 stale。
        """
        revision = self.repo.get_manual_revision(book_id)
        overrides = self.repo.list_manual_overrides(book_id)
        payload = json.dumps(
            [
                {
                    "kind": row["target_kind"],
                    "target": row["target_id"],
                    "value": row["value_json"],
                }
                for row in overrides
            ],
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(f"{revision}|{payload}".encode("utf-8")).hexdigest()
