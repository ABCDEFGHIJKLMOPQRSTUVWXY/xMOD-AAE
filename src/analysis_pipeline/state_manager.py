# -*- coding: utf-8 -*-
"""Narrative State（参考文档 §13、§36）。

每个 chunk 分析后更新叙事状态并持久化（narrative_states 表），
注入下一 chunk 的 ContextWindow；analyzer 输出的
events / facts / relationship_updates / character_updates 落到
memory_items / relationships / character_states 表（基础版）。

状态字段有界（滚动窗口）：recent_dialogue ≤ 10、major_events ≤ 8、
relationship_updates ≤ 8、important_facts ≤ 20、active_characters ≤ 20，
防止 Prompt 无限增长（Knowledge 只压缩 Context，不真正遗忘）。
"""
from __future__ import annotations

import json

from analysis_pipeline.models import (
    AnalysisChunk,
    AnalysisResult,
    MemoryItem,
    NarrativeState,
)
from storage.repository import AnalysisRepository

_ACTIVE_CHARACTER_LIMIT = 20
_DIALOGUE_LIMIT = 10
_EVENTS_LIMIT = 8
_RELATIONSHIP_LIMIT = 8
_FACTS_LIMIT = 20


class StateManager:
    def __init__(self, repo: AnalysisRepository, book_id: str):
        self.repo = repo
        self.book_id = book_id

    # ── 状态更新 ───────────────────────────────────────────────────
    def update(
        self,
        chunk: AnalysisChunk,
        context,
        result: AnalysisResult,
    ) -> NarrativeState:
        prev = getattr(context, "narrative_state", None) or NarrativeState()

        new = NarrativeState()
        new.current_chapter = chunk.chapter_index
        scene_row = self.repo.get_scene_by_offset(
            self.book_id, chunk.global_start
        )
        new.current_scene_id = (
            scene_row["id"] if scene_row else prev.current_scene_id
        )

        # 活跃角色滚动：本 chunk 说话人入列，去重、限长、保序
        speaker_ids: list[int] = []
        for assignment in result.dialogues:
            if assignment.speaker_id is not None:
                speaker_ids.append(assignment.speaker_id)
        active = [cid for cid in prev.active_characters if cid not in speaker_ids]
        active.extend(dict.fromkeys(speaker_ids))
        new.active_characters = active[-_ACTIVE_CHARACTER_LIMIT:]

        updates = [str(r) for r in result.relationship_updates]
        new.relationship_updates = (
            prev.relationship_updates + updates
        )[-_RELATIONSHIP_LIMIT:]

        new.major_events = (
            prev.major_events + list(result.events)
        )[-_EVENTS_LIMIT:]

        new.recent_summary = result.block_summary or prev.recent_summary

        dialogue_texts = [
            a.text or ""
            for a in result.dialogues
            if (a.text or "").strip()
        ]
        new.recent_dialogue = (
            prev.recent_dialogue + dialogue_texts
        )[-_DIALOGUE_LIMIT:]

        merged_facts = list(prev.important_facts)
        for fact in result.facts:
            if fact and fact not in merged_facts:
                merged_facts.append(fact)
        new.important_facts = merged_facts[-_FACTS_LIMIT:]

        return new

    def persist(self, chunk_id: str, state: NarrativeState):
        self.repo.save_narrative_state(self.book_id, chunk_id, state)

    # ── Knowledge Base 落库（基础版）───────────────────────────────
    def apply_result_to_kb(
        self,
        chunk: AnalysisChunk,
        result: AnalysisResult,
        revision_id: str = "",
        chunk_plan_id: str = "",
        attempt_id: int | None = None,
    ):
        """events/facts → memory_items；relationship_updates → relationships；
        character_updates → characters + character_states。

        revision/plan/attempt 是来源身份（P2-05）：检索时 JOIN 有效结果指针，
        来源失效（换修订、换计划、重新发布）后这些知识自动不再注入。
        """
        existing_contents = {
            r["content"]
            for r in self.repo.get_memory_items(self.book_id, limit=10000)
        }
        # 本 chunk 内新增的 content 也要进集合，否则同一 chunk 的重复
        # fact/event 会各插一行（同一 content 在一次调用内不会去重）。
        for fact in result.facts:
            if fact and fact not in existing_contents:
                self.repo.upsert_memory_item(
                    MemoryItem(
                        book_id=self.book_id,
                        item_type="fact",
                        content=fact,
                        priority=5,
                        last_used_chunk=chunk.sequence,
                        status="active",
                        source_chapter=chunk.chapter_index,
                        source_chunk_sequence=chunk.sequence,
                        source_chunk_id=chunk.chunk_id,
                        source_revision_id=revision_id,
                        source_chunk_plan_id=chunk_plan_id,
                        source_attempt_id=attempt_id,
                    )
                )
                existing_contents.add(fact)
        for event in result.events:
            if event and event not in existing_contents:
                self.repo.upsert_memory_item(
                    MemoryItem(
                        book_id=self.book_id,
                        item_type="event",
                        content=event,
                        priority=4,
                        last_used_chunk=chunk.sequence,
                        status="active",
                        source_chapter=chunk.chapter_index,
                        source_chunk_sequence=chunk.sequence,
                        source_chunk_id=chunk.chunk_id,
                        source_revision_id=revision_id,
                        source_chunk_plan_id=chunk_plan_id,
                        source_attempt_id=attempt_id,
                    )
                )
                existing_contents.add(event)

        # 关系落库时带上来源段（§20 source_segment_id）：此前恒为 None，
        # relationships 无法回溯到证据句。
        source_segment_id = self._first_dialogue_segment_id(chunk)

        for rel in result.relationship_updates:
            self._save_relationship(
                rel,
                chunk,
                source_segment_id,
                revision_id=revision_id,
                chunk_plan_id=chunk_plan_id,
                attempt_id=attempt_id,
            )

        for update in result.character_updates:
            self._apply_character_update(update, chunk)

    def _first_dialogue_segment_id(self, chunk: AnalysisChunk) -> int | None:
        """本 chunk 首个对白段的段行 id（关系/状态证据来源）。"""
        rows = self.repo.get_segments(self.book_id)
        for row in rows:
            if (
                row["type"] == "dialogue"
                and row["global_start"] >= chunk.global_start
                and row["global_end"] <= chunk.global_end
            ):
                return row["id"]
        return None

    def _save_relationship(
        self,
        rel: dict,
        chunk: AnalysisChunk,
        source_segment_id: int | None = None,
        revision_id: str = "",
        chunk_plan_id: str = "",
        attempt_id: int | None = None,
    ):
        name_a = str(rel.get("character_a", "")).strip()
        name_b = str(rel.get("character_b", "")).strip()
        if not name_a or not name_b:
            return
        a = self.repo.get_character_by_name(self.book_id, name_a)
        b = self.repo.get_character_by_name(self.book_id, name_b)
        if a is None or b is None:
            return
        try:
            confidence = float(rel.get("confidence", 0.6))
        except (TypeError, ValueError):
            confidence = 0.6
        self.repo.save_relationship(
            book_id=self.book_id,
            character_a=a["id"],
            character_b=b["id"],
            relationship_type=str(rel.get("relationship_type", "")),
            status=str(rel.get("status", "")),
            confidence=confidence,
            source_segment_id=source_segment_id,
            first_seen_chapter=chunk.chapter_index,
            source_revision_id=revision_id,
            source_chunk_plan_id=chunk_plan_id,
            source_attempt_id=attempt_id,
        )

    def _apply_character_update(self, update: dict, chunk: AnalysisChunk):
        name = str(update.get("name", "")).strip()
        if not name:
            return
        char = self.repo.get_character_by_name(self.book_id, name)
        if char is None:
            return
        fields = {}
        for key in ("speaking_style", "summary", "role_type", "gender", "age_group"):
            value = update.get(key)
            if value:
                fields[key] = str(value)
        if fields:
            self.repo.update_character(char["id"], **fields)
        for key in ("speaking_style", "summary"):
            value = update.get(key)
            if value:
                self.repo.upsert_character_state(
                    character_id=char["id"],
                    scene_id=None,
                    state_type=key,
                    state_value=str(value),
                    source_segment_id=None,
                )

    # ── 恢复 ───────────────────────────────────────────────────────
    @staticmethod
    def load_state(repo: AnalysisRepository, book_id: str) -> NarrativeState:
        row = repo.get_latest_narrative_state(book_id)
        return StateManager._from_row(row)

    @staticmethod
    def load_state_at(
        repo: AnalysisRepository, state_id: int
    ) -> NarrativeState:
        return StateManager._from_row(repo.get_narrative_state_by_id(state_id))

    @staticmethod
    def _from_row(row: dict | None) -> NarrativeState:
        if row is None:
            return NarrativeState()
        try:
            payload = json.loads(row["state_json"] or "{}")
        except json.JSONDecodeError:
            return NarrativeState()
        return NarrativeState(
            current_chapter=int(payload.get("current_chapter", 0)),
            current_scene_id=payload.get("current_scene_id"),
            active_characters=[
                int(c) for c in payload.get("active_characters", []) or []
            ],
            relationship_updates=list(payload.get("relationship_updates", []) or []),
            major_events=list(payload.get("major_events", []) or []),
            recent_summary=str(payload.get("recent_summary", "")),
            recent_dialogue=list(payload.get("recent_dialogue", []) or []),
            important_facts=list(payload.get("important_facts", []) or []),
        )
