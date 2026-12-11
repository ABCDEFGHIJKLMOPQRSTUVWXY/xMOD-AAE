# -*- coding: utf-8 -*-
"""V2 存储层：AnalysisRepository（参考文档 §19、§20）。

连接生命周期：与 CharacterStore 相同模式 —— 懒连接、check_same_thread=False、
WAL + foreign_keys=ON；多线程（后台 QThread）下各线程共享同一连接，
写操作必须走 try/commit/rollback 模式。用毕调用 close()。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from typing import Any, Iterable

from analysis_pipeline.models import (
    AnalysisResult,
    MemoryItem,
    NarrativeState,
    SceneInfo,
    SpeakerAssignment,
)
from storage import revisions
from storage.connection import TransactionalStorage, atomic, get_database
from storage.errors import RepositoryQueryError, RepositoryWriteError

# 允许 UPDATE 的 characters 列白名单（防注入）
_CHARACTER_FIELDS = {
    "canonical_name",
    "gender",
    "age_group",
    "personality",
    "role_type",
    "speaking_style",
    "summary",
    "voice_id",
    "voice_params",
    "first_seen",
    "last_seen",
    "appearance_count",
    "status",
    "pinned",
    "driver",
}


class AnalysisRepository(TransactionalStorage):
    """V2 仓储。

    连接与事务统一走 storage.connection（P1-01）：连接按线程分配、单条写语句
    自动提交；需要原子性时用 repo.transaction()，事务内的写方法不再自行提交。
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._db = get_database(db_path)

    def _connect(self) -> sqlite3.Connection:
        return self._db.connection()

    def close(self):
        self._db.close_thread_connection()

    def _rows(self, sql: str, params: tuple = ()) -> list[dict]:
        """查询失败必须抛出：返回空列表会把「库坏了」伪装成「没有数据」。"""
        try:
            conn = self._connect()
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        except sqlite3.Error as exc:
            raise RepositoryQueryError(sql, exc) from exc

    def _one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    # ── 书籍结构：chapters / segments ─────────────────────────────
    @atomic
    def sync_book_structure(self, book_id: str, chapters: list[dict]) -> list[int]:
        """持久化章节与段级分段结果（打开书籍时调用）。

        Args:
            chapters: 每项 {"title", "content", "paragraphs": [{
                "text": 段落文本（segments 偏移的相对基准）,
                "segments": [{"text", "start", "end", "is_dialogue", "speaker"}]}]}

        坐标：chapter.start_offset/end_offset、segment.global_start/global_end
        相对全书文本（各章 content 以 "\\n\\n" 连接）；segment.start_offset/
        end_offset 相对所在段落。重解析会删除旧 chapters（segments 级联）。

        归属保留：重解析前先捕获既有 speaker_id/scene_id（按
        chapter_index/para_index/span_index/text 定位）与 scenes 行，
        重建后回填，保证中断续跑（get_done_chunks 跳过已分析 chunk）
        不丢失归属。
        """
        conn = self._connect()
        chapter_ids: list[int] = []
        try:
            attribution = self._capture_segment_attribution(conn, book_id)
            scenes = self._capture_scenes(conn, book_id)
            # scenes 行会被级联删除重建：scene_characters 必须先捕获，
            # 否则重解析（打开书籍即触发）会静默丢掉场景在场角色。
            scene_characters = self._capture_scene_characters(conn, book_id)
            conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))

            # ── 第一遍：重建 chapters（收集 chapter_index → 新行 id）──
            chapter_id_by_index: dict[int, int] = {}
            chapter_start_by_index: dict[int, int] = {}
            global_cursor = 0
            for ch_idx, chapter in enumerate(chapters):
                title = chapter["title"]
                content = chapter["content"]
                content_hash = hashlib.sha1(content.encode("utf-8")).hexdigest()

                start = global_cursor
                end = global_cursor + len(content)
                cur = conn.execute(
                    """INSERT INTO chapters
                       (book_id, chapter_index, title, start_offset, end_offset,
                        content_hash)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (book_id, ch_idx, title, start, end, content_hash),
                )
                chapter_id_by_index[ch_idx] = cur.lastrowid
                chapter_start_by_index[ch_idx] = start
                chapter_ids.append(cur.lastrowid)
                global_cursor = end + 2

            # ── 恢复 scenes（保留原 id，避免 segments.scene_id 悬空）──
            for scene in scenes:
                scene_chapter_id = chapter_id_by_index.get(
                    scene["chapter_index"]
                )
                conn.execute(
                    """INSERT INTO scenes
                       (id, book_id, chapter_id, scene_index, start_offset,
                        end_offset, location, time_context, summary,
                        current_event, emotional_context, confidence)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        scene["id"],
                        scene["book_id"],
                        scene_chapter_id,
                        scene["scene_index"],
                        scene["start_offset"],
                        scene["end_offset"],
                        scene["location"],
                        scene["time_context"],
                        scene["summary"],
                        scene["current_event"],
                        scene["emotional_context"],
                        scene["confidence"],
                    ),
                )

            # ── 恢复 scenes 行保留的 scene_characters ────────────────
            for row in scene_characters:
                conn.execute(
                    """INSERT INTO scene_characters
                       (scene_id, character_id, name, source)
                       VALUES (?, ?, ?, ?)""",
                    (
                        row["scene_id"],
                        row["character_id"],
                        row["name"],
                        row["source"],
                    ),
                )

            # ── 第二遍：重建 segments（回填保留的归属）────────────────
            for ch_idx, chapter in enumerate(chapters):
                chapter_id = chapter_id_by_index[ch_idx]
                content = chapter["content"]
                paragraphs = chapter.get("paragraphs", [])
                start = chapter_start_by_index[ch_idx]

                # 段落偏移：段落列表（含标题行）精确铺满 content，
                # 以 find 逐段定位（strip 导致空白差异时回退累计游标）。
                # span_index 为段内对白序号（dialogue-relative，与
                # segment_id "s{span}" 一致）；旁白分段记 -1。
                para_cursor = 0
                segment_index = 0
                for para_idx, para in enumerate(paragraphs):
                    para_text = para["text"]
                    pos = content.find(para_text, para_cursor)
                    if pos < 0:
                        pos = para_cursor
                    para_cursor = pos
                    dialogue_counter = 0
                    for seg in para.get("segments", []):
                        is_dialogue = bool(seg.get("is_dialogue"))
                        stored_span = dialogue_counter if is_dialogue else -1
                        seg_start = para_cursor + int(seg["start"])
                        seg_end = para_cursor + int(seg["end"])
                        seg_text = seg.get("text", "")
                        old = attribution.get(
                            (ch_idx, para_idx, stored_span, seg_text)
                        )
                        old_speaker_id = old[0] if old else seg.get("speaker_id")
                        old_scene_id = old[1] if old else None
                        old_source = old[2] if old else ""
                        conn.execute(
                            """INSERT INTO segments
                               (chapter_id, segment_index, type, text,
                                start_offset, end_offset, global_start,
                                global_end, para_index, span_index,
                                speaker_id, scene_id, speaker_source)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                chapter_id,
                                segment_index,
                                "dialogue" if is_dialogue else "narration",
                                seg_text,
                                seg["start"],
                                seg["end"],
                                start + seg_start,
                                start + seg_end,
                                para_idx,
                                stored_span,
                                old_speaker_id,
                                old_scene_id,
                                old_source,
                            ),
                        )
                        if is_dialogue:
                            dialogue_counter += 1
                        segment_index += 1
                    para_cursor += len(para_text) + 2

            # 结构定稿后登记 legacy 身份：同一份结构 → 同一个 revision_id，
            # 结构变了 → 新修订（旧修订与其有效结果保留，P1-07 负责回退读取）。
            from storage.identity import register_legacy_identity

            register_legacy_identity(conn, book_id)

            self._commit(conn)
            return chapter_ids
        except Exception:
            self._rollback(conn)
            print(
                f"[AnalysisRepository] sync_book_structure error for {book_id}",
                file=sys.stderr,
            )
            raise

    def _capture_scenes(
        self, conn: sqlite3.Connection, book_id: str
    ) -> list[dict]:
        """重解析前捕获 scenes 行（含 chapter_index，供重建时重映射）。"""
        rows = conn.execute(
            """SELECT s.*, c.chapter_index AS chapter_index
               FROM scenes s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ?""",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def _capture_scene_characters(
        self, conn: sqlite3.Connection, book_id: str
    ) -> list[dict]:
        """重解析前捕获 scene_characters 行（scene_id 保持不变即可原样回填）。"""
        rows = conn.execute(
            """SELECT sc.scene_id, sc.character_id, sc.name, sc.source
               FROM scene_characters sc
               JOIN scenes s ON s.id = sc.scene_id
               JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ?""",
            (book_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def _capture_segment_attribution(
        self, conn: sqlite3.Connection, book_id: str
    ) -> dict[tuple[int, int, int, str], tuple[int | None, int | None, str]]:
        """重解析前捕获 segments 归属，key = (chapter_index, para_index, span_index, text)。

        text 参与 key：重解析后偏移可能微调，用文本保证归属回填到同一段。
        返回 (speaker_id, scene_id, speaker_source)。
        """
        rows = conn.execute(
            """SELECT c.chapter_index, s.para_index, s.span_index,
                      s.text, s.speaker_id, s.scene_id, s.speaker_source
               FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ?""",
            (book_id,),
        ).fetchall()
        return {
            (r["chapter_index"], r["para_index"], r["span_index"], r["text"]): (
                r["speaker_id"],
                r["scene_id"],
                r["speaker_source"] or "",
            )
            for r in rows
        }

    def get_chapters(self, book_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM chapters WHERE book_id = ? ORDER BY chapter_index",
            (book_id,),
        )

    def get_chapter_by_index(self, book_id: str, chapter_index: int) -> dict | None:
        return self._one(
            "SELECT * FROM chapters WHERE book_id = ? AND chapter_index = ?",
            (book_id, chapter_index),
        )

    def get_segments(self, book_id: str) -> list[dict]:
        return self._rows(
            """SELECT s.*, c.chapter_index
               FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ?
               ORDER BY c.chapter_index, s.segment_index""",
            (book_id,),
        )

    def get_segments_by_chapter(self, chapter_id: int) -> list[dict]:
        return self._rows(
            "SELECT * FROM segments WHERE chapter_id = ? ORDER BY segment_index",
            (chapter_id,),
        )

    def get_dialogue_segments(self, book_id: str) -> list[dict]:
        return self._rows(
            """SELECT s.*, c.chapter_index
               FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ? AND s.type = 'dialogue'
               ORDER BY c.chapter_index, s.segment_index""",
            (book_id,),
        )

    def recent_dialogue_speakers(self, book_id: str, before: int, limit: int = 5) -> list[str]:
        rows = self._rows(
            """SELECT COALESCE(NULLIF(c.canonical_name, ''), c.name) AS name
               FROM segments s JOIN chapters ch ON ch.id = s.chapter_id
               JOIN characters c ON c.id = s.speaker_id AND c.book_id = ch.book_id
               WHERE ch.book_id = ? AND s.type = 'dialogue' AND s.global_end <= ?
               ORDER BY s.global_end DESC, s.id DESC LIMIT ?""",
            (book_id, before, limit),
        )
        return [row["name"] for row in reversed(rows)]

    def dialogue_segments_starting_in(self, book_id: str, start: int, end: int) -> list[dict]:
        return self._rows(
            """SELECT s.*, c.chapter_index
               FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ? AND s.type = 'dialogue'
                 AND s.global_start >= ? AND s.global_start < ?
               ORDER BY s.global_start, s.id""",
            (book_id, start, end),
        )

    def resolve_segment(self, book_id: str, segment_id: str) -> dict | None:
        """按程序生成的 segment_id（"ch{index}:p{para}:s{span}"）查段。"""
        parts = segment_id.split(":")
        if len(parts) != 3:
            return None
        try:
            ch_index = int(parts[0].removeprefix("ch"))
            para = int(parts[1].removeprefix("p"))
            span = int(parts[2].removeprefix("s"))
        except ValueError:
            return None
        return self._one(
            """SELECT s.*, c.chapter_index
               FROM segments s JOIN chapters c ON c.id = s.chapter_id
               WHERE c.book_id = ? AND c.chapter_index = ?
                 AND s.para_index = ? AND s.span_index = ?""",
            (book_id, ch_index, para, span),
        )

    @atomic
    def update_segment_attribution(
        self,
        segment_id: int,
        speaker_id: int | None,
        scene_id: int | None = None,
        source: str = "",
    ):
        """写入段级说话人归属；source 标记来源（'manual'=人工指定，''=LLM）。"""
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE segments SET speaker_id = ?, scene_id = COALESCE(?, scene_id), "
                "speaker_source = ? WHERE id = ?",
                (speaker_id, scene_id, source, segment_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_segment_attribution", exc) from exc

    # ── characters / aliases ───────────────────────────────────────
    def get_character_by_name(self, book_id: str, name: str) -> dict | None:
        return self._one(
            "SELECT * FROM characters WHERE book_id = ? AND (name = ? OR canonical_name = ?)",
            (book_id, name, name),
        )

    def get_character(self, character_id: int) -> dict | None:
        return self._one("SELECT * FROM characters WHERE id = ?", (character_id,))

    def list_characters(self, book_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM characters WHERE book_id = ? ORDER BY id", (book_id,)
        )

    @atomic
    def get_or_create_character(
        self,
        book_id: str,
        name: str,
        canonical_name: str = "",
        role_type: str = "未知",
        first_seen: str = "",
        first_seen_chapter: int | None = None,
    ) -> int:
        """按名字（name 或 canonical_name）查找角色，找不到则创建并返回 id。"""
        existing = self.get_character_by_name(book_id, name)
        if existing:
            return existing["id"]
        conn = self._connect()
        try:
            cur = conn.execute(
                """INSERT INTO characters
                   (book_id, name, canonical_name, role_type, first_seen, status,
                    first_seen_chapter)
                   VALUES (?, ?, ?, ?, ?, 'active', ?)""",
                (
                    book_id,
                    name,
                    canonical_name or name,
                    role_type,
                    first_seen,
                    first_seen_chapter,
                ),
            )
            self._commit(conn)
            return cur.lastrowid
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("get_or_create_character", exc) from exc

    @atomic
    def update_character(self, character_id: int, **fields):
        allowed = {k: v for k, v in fields.items() if k in _CHARACTER_FIELDS}
        if not allowed:
            return
        assignments = ", ".join(f"{k} = ?" for k in allowed)
        try:
            conn = self._connect()
            conn.execute(
                f"UPDATE characters SET {assignments} WHERE id = ?",
                (*allowed.values(), character_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_character", exc) from exc

    @atomic
    def add_alias(
        self,
        character_id: int,
        alias: str,
        alias_type: str = "nickname",
        confidence: float = 0.0,
        source: str = "",
        first_seen_chapter: int | None = None,
    ):
        try:
            conn = self._connect()
            conn.execute(
                """INSERT OR IGNORE INTO character_aliases
                   (character_id, alias, alias_type, confidence, source,
                    first_seen_chapter)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    character_id,
                    alias,
                    alias_type,
                    confidence,
                    source,
                    first_seen_chapter,
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("add_alias", exc) from exc

    def get_alias(self, book_id: str, alias: str) -> dict | None:
        rows = self.find_aliases(book_id, alias)
        return rows[0] if rows else None

    def find_aliases(self, book_id: str, alias: str) -> list[dict]:
        return self._rows(
            """SELECT a.*, COALESCE(NULLIF(c.canonical_name, ''), c.name) AS canonical_name
               FROM character_aliases a
               JOIN characters c ON c.id = a.character_id
               WHERE c.book_id = ? AND a.alias = ? ORDER BY a.id""",
            (book_id, alias),
        )

    def list_aliases(self, book_id: str) -> list[dict]:
        return self._rows(
            """SELECT a.*, COALESCE(NULLIF(c.canonical_name, ''), c.name) AS canonical_name
               FROM character_aliases a
               JOIN characters c ON c.id = a.character_id
               WHERE c.book_id = ? ORDER BY a.id""",
            (book_id,),
        )

    # ── scenes ─────────────────────────────────────────────────────
    @atomic
    def save_scene(self, scene: SceneInfo) -> int:
        conn = self._connect()
        try:
            cur = conn.execute(
                """INSERT INTO scenes
                   (book_id, chapter_id, scene_index, start_offset, end_offset,
                    location, time_context, summary, current_event,
                    emotional_context, confidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    scene.book_id,
                    scene.chapter_id,
                    scene.scene_index,
                    scene.start_offset,
                    scene.end_offset,
                    scene.location,
                    scene.time_context,
                    scene.summary,
                    scene.current_event,
                    scene.emotional_context,
                    scene.confidence,
                ),
            )
            self._commit(conn)
            return cur.lastrowid
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_scene", exc) from exc

    def get_scenes(self, book_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM scenes WHERE book_id = ? ORDER BY id", (book_id,)
        )

    def get_scene(self, scene_id: int) -> dict | None:
        return self._one("SELECT * FROM scenes WHERE id = ?", (scene_id,))

    # ── 场景↔角色（§12 Scene.characters，schema v3）─────────────────
    @atomic
    def replace_scene_characters(
        self, scene_id: int, names: list[str], source: str = "llm"
    ):
        """整体替换某场景的在场角色（幂等重跑：先删后插）。"""
        cleaned = [n.strip() for n in names if str(n).strip()]
        try:
            conn = self._connect()
            conn.execute(
                "DELETE FROM scene_characters WHERE scene_id = ?", (scene_id,)
            )
            for name in dict.fromkeys(cleaned):
                conn.execute(
                    """INSERT INTO scene_characters (scene_id, name, source)
                       VALUES (?, ?, ?)""",
                    (scene_id, name, source),
                )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("replace_scene_characters", exc) from exc

    @atomic
    def link_scene_characters(self, scene_id: int, book_id: str):
        """把场景内已能解析的称呼回填 character_id（按 name/canonical 匹配）。

        book_id 必须参与匹配：不同书里同名角色（「张三」）不得互相串。
        """
        try:
            conn = self._connect()
            rows = conn.execute(
                "SELECT id, name FROM scene_characters WHERE scene_id = ?",
                (scene_id,),
            ).fetchall()
            for row in rows:
                char = self._one(
                    """SELECT id FROM characters
                       WHERE book_id = ? AND (name = ? OR canonical_name = ?)""",
                    (book_id, row["name"], row["name"]),
                )
                if char is not None:
                    conn.execute(
                        "UPDATE scene_characters SET character_id = ? WHERE id = ?",
                        (char["id"], row["id"]),
                    )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("link_scene_characters", exc) from exc

    def get_scene_characters(self, scene_id: int) -> list[dict]:
        """场景在场角色；character_id 可能为 NULL（尚未解析的称呼）。"""
        return self._rows(
            """SELECT sc.id, sc.scene_id, sc.character_id, sc.name, sc.source,
                      c.name AS canonical_name
               FROM scene_characters sc
               LEFT JOIN characters c ON c.id = sc.character_id
               WHERE sc.scene_id = ?
               ORDER BY sc.id""",
            (scene_id,),
        )

    @atomic
    def clear_scene_characters_for_range(
        self, book_id: str, global_start: int, global_end: int
    ):
        """清空区间内场景的到场角色（局部重分析时随场景一起重建）。"""
        try:
            conn = self._connect()
            conn.execute(
                """DELETE FROM scene_characters WHERE scene_id IN (
                       SELECT id FROM scenes
                       WHERE book_id = ? AND start_offset >= ? AND end_offset <= ?
                   )""",
                (book_id, global_start, global_end),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_scene_characters_for_range", exc) from exc

    def get_scene_by_offset(self, book_id: str, global_offset: int) -> dict | None:
        return self._one(
            """SELECT * FROM scenes
               WHERE book_id = ? AND start_offset <= ? AND end_offset > ?
               ORDER BY id LIMIT 1""",
            (book_id, global_offset, global_offset),
        )

    # ── narrative states ───────────────────────────────────────────
    @atomic
    def save_narrative_state(self, book_id: str, chunk_id: str, state: NarrativeState):
        payload = json.dumps(
            {
                "current_chapter": state.current_chapter,
                "current_scene_id": state.current_scene_id,
                "active_characters": state.active_characters,
                "relationship_updates": state.relationship_updates,
                "major_events": state.major_events,
                "recent_summary": state.recent_summary,
                "recent_dialogue": state.recent_dialogue,
                "important_facts": state.important_facts,
            },
            ensure_ascii=False,
        )
        try:
            conn = self._connect()
            conn.execute(
                """INSERT INTO narrative_states
                   (book_id, chunk_id, current_scene_id, summary, state_json)
                   VALUES (?, ?, ?, ?, ?)""",
                (book_id, chunk_id, state.current_scene_id, state.recent_summary, payload),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_narrative_state", exc) from exc

    def get_latest_narrative_state(self, book_id: str) -> dict | None:
        return self._one(
            """SELECT * FROM narrative_states
               WHERE book_id = ? ORDER BY id DESC LIMIT 1""",
            (book_id,),
        )

    def get_narrative_state_by_id(self, state_id: int) -> dict | None:
        return self._one(
            "SELECT * FROM narrative_states WHERE id = ?", (state_id,)
        )

    # ── analysis results / processing history ──────────────────────
    @atomic
    def save_analysis_result(
        self,
        book_id: str,
        chunk_id: str,
        result: AnalysisResult,
        status: str = "ok",
        confidence: float = 0.0,
        version_id: int | None = None,
    ):
        payload = json.dumps(
            {
                "block_summary": result.block_summary,
                "scenes": [s.__dict__ for s in result.scenes],
                "dialogues": [d.__dict__ for d in result.dialogues],
                "new_characters": [c.__dict__ for c in result.new_characters],
                "character_updates": result.character_updates,
                "relationship_updates": result.relationship_updates,
                "events": result.events,
                "facts": result.facts,
            },
            ensure_ascii=False,
        )
        try:
            conn = self._connect()
            conn.execute(
                """INSERT INTO analysis_results
                   (book_id, chunk_id, analysis_version_id, result_json, status, confidence)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (book_id, chunk_id, version_id, payload, status, confidence),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_analysis_result", exc) from exc

    def get_analysis_result(self, book_id: str, chunk_id: str) -> dict | None:
        """取该块最新一次结果（历史按版本追加，读取只认最新）。"""
        return self._one(
            "SELECT * FROM analysis_results WHERE book_id = ? AND chunk_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (book_id, chunk_id),
        )

    @atomic
    def clear_analysis_result(self, book_id: str, chunk_id: str):
        try:
            conn = self._connect()
            conn.execute(
                "DELETE FROM analysis_results WHERE book_id = ? AND chunk_id = ?",
                (book_id, chunk_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_analysis_result", exc) from exc

    @atomic
    def clear_processing_history(self, book_id: str, chunk_id: str):
        try:
            conn = self._connect()
            conn.execute(
                "DELETE FROM processing_history WHERE book_id = ? AND chunk_id = ?",
                (book_id, chunk_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_processing_history", exc) from exc

    @atomic
    def clear_narrative_state(self, book_id: str, chunk_id: str):
        try:
            conn = self._connect()
            conn.execute(
                "DELETE FROM narrative_states WHERE book_id = ? AND chunk_id = ?",
                (book_id, chunk_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_narrative_state", exc) from exc

    @atomic
    def clear_segment_attribution_for_range(
        self, book_id: str, global_start: int, global_end: int
    ):
        """清空区间内的段级归属；人工指定（speaker_source='manual'）保留。"""
        try:
            conn = self._connect()
            conn.execute(
                """UPDATE segments SET speaker_id = NULL, scene_id = NULL
                   WHERE chapter_id IN (
                       SELECT id FROM chapters WHERE book_id = ?
                   )
                   AND global_start >= ? AND global_end <= ?
                   AND (speaker_source IS NULL OR speaker_source != 'manual')""",
                (book_id, global_start, global_end),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_segment_attribution", exc) from exc

    @atomic
    def clear_scenes_for_range(
        self, book_id: str, global_start: int, global_end: int
    ):
        try:
            conn = self._connect()
            conn.execute(
                "DELETE FROM scenes WHERE book_id = ? "
                "AND start_offset >= ? AND end_offset <= ?",
                (book_id, global_start, global_end),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_scenes_for_range", exc) from exc

    def get_processed_chunks(self, book_id: str, status: str = "ok") -> set[str]:
        """已分析 chunk 集合（断点续跑用）。

        status 默认 "ok"（只续跑成功的）；传空串返回全部。
        """
        if status:
            return {
                r["chunk_id"]
                for r in self._rows(
                    "SELECT DISTINCT chunk_id FROM analysis_results "
                    "WHERE book_id = ? AND status = ?",
                    (book_id, status),
                )
            }
        return {
            r["chunk_id"]
            for r in self._rows(
                "SELECT DISTINCT chunk_id FROM analysis_results "
                "WHERE book_id = ?",
                (book_id,),
            )
        }

    def get_done_chunks(self, book_id: str) -> set[str]:
        """已入库且无需自动重跑的 chunk（ok + low_confidence）。

        仅 failed 的 chunk 会被全量分析重跑；低置信度结果保留在库中，
        供局部重新分析（M9）定向处理。
        """
        return {
            r["chunk_id"]
            for r in self._rows(
                "SELECT DISTINCT chunk_id FROM analysis_results "
                "WHERE book_id = ? AND status != 'failed'",
                (book_id,),
            )
        }

    @atomic
    def start_stage(self, book_id: str, chunk_id: str, stage: str) -> int:
        conn = self._connect()
        try:
            cur = conn.execute(
                """INSERT INTO processing_history
                   (book_id, chunk_id, stage, status)
                   VALUES (?, ?, ?, 'running')""",
                (book_id, chunk_id, stage),
            )
            self._commit(conn)
            return cur.lastrowid
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("start_stage", exc) from exc
            return -1

    @atomic
    def finish_stage(
        self, history_id: int, status: str = "done", error_message: str = ""
    ):
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE processing_history SET status = ?, finished_at = "
                "datetime('now'), error_message = ? WHERE id = ?",
                (status, error_message, history_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("finish_stage", exc) from exc

    def get_processing_history(self, book_id: str, chunk_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM processing_history WHERE book_id = ? AND chunk_id = ? "
            "ORDER BY id",
            (book_id, chunk_id),
        )

    # ── character states / relationships ──────────────────────────
    @atomic
    def upsert_character_state(
        self,
        character_id: int,
        scene_id: int | None,
        state_type: str,
        state_value: str,
        source_segment_id: int | None,
    ):
        try:
            conn = self._connect()
            conn.execute(
                """INSERT INTO character_states
                   (character_id, scene_id, state_type, state_value,
                    source_segment_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (character_id, scene_id, state_type, state_value, source_segment_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("upsert_character_state", exc) from exc

    @atomic
    def save_relationship(
        self,
        book_id: str,
        character_a: int,
        character_b: int,
        relationship_type: str,
        status: str,
        confidence: float,
        source_segment_id: int | None,
        first_seen_chapter: int | None = None,
        source_revision_id: str = "",
        source_chunk_plan_id: str = "",
        source_attempt_id: int | None = None,
    ):
        try:
            conn = self._connect()
            conn.execute(
                """INSERT INTO relationships
                   (book_id, character_a, character_b, relationship_type,
                    status, confidence, source_segment_id, updated_at,
                    first_seen_chapter, source_revision_id,
                    source_chunk_plan_id, source_attempt_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), ?, ?, ?, ?)""",
                (
                    book_id,
                    character_a,
                    character_b,
                    relationship_type,
                    status,
                    confidence,
                    source_segment_id,
                    first_seen_chapter,
                    source_revision_id,
                    source_chunk_plan_id,
                    source_attempt_id,
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_relationship", exc) from exc

    def get_relationships(self, book_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM relationships WHERE book_id = ? ORDER BY id DESC",
            (book_id,),
        )

    def get_character_states(self, book_id: str) -> list[dict]:
        return self._rows(
            """SELECT cs.*, c.name AS character_name
               FROM character_states cs
               JOIN characters c ON c.id = cs.character_id
               WHERE c.book_id = ? ORDER BY cs.id""",
            (book_id,),
        )

    # ── memory items ───────────────────────────────────────────────
    @atomic
    def upsert_memory_item(self, item: MemoryItem):
        try:
            conn = self._connect()
            if item.item_id:
                conn.execute(
                    """UPDATE memory_items SET item_type = ?, entity_id = ?,
                       content = ?, priority = ?, last_used_chunk = ?, status = ?,
                       source_chapter = ?, source_chunk_sequence = ?,
                       source_chunk_id = ?, source_revision_id = ?,
                       source_chunk_plan_id = ?, source_attempt_id = ?
                       WHERE id = ?""",
                    (
                        item.item_type,
                        item.entity_id,
                        item.content,
                        item.priority,
                        item.last_used_chunk,
                        item.status,
                        item.source_chapter,
                        item.source_chunk_sequence,
                        item.source_chunk_id,
                        item.source_revision_id,
                        item.source_chunk_plan_id,
                        item.source_attempt_id,
                        item.item_id,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO memory_items
                       (book_id, item_type, entity_id, content, priority,
                        last_used_chunk, status, source_chapter,
                        source_chunk_sequence, source_chunk_id,
                        source_revision_id, source_chunk_plan_id,
                        source_attempt_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item.book_id,
                        item.item_type,
                        item.entity_id,
                        item.content,
                        item.priority,
                        item.last_used_chunk,
                        item.status,
                        item.source_chapter,
                        item.source_chunk_sequence,
                        item.source_chunk_id,
                        item.source_revision_id,
                        item.source_chunk_plan_id,
                        item.source_attempt_id,
                    ),
                )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("upsert_memory_item", exc) from exc

    def get_memory_items(
        self, book_id: str, status: str = "", limit: int = 100
    ) -> list[dict]:
        if status:
            return self._rows(
                "SELECT * FROM memory_items WHERE book_id = ? AND status = ? "
                "ORDER BY priority DESC, id LIMIT ?",
                (book_id, status, limit),
            )
        return self._rows(
            "SELECT * FROM memory_items WHERE book_id = ? "
            "ORDER BY priority DESC, id LIMIT ?",
            (book_id, limit),
        )

    # ── analysis versions ──────────────────────────────────────────
    @atomic
    def create_analysis_version(
        self,
        book_id: str,
        version_name: str,
        model_name: str = "",
        prompt_version: str = "",
        analyzer_version: str = "",
    ) -> int:
        conn = self._connect()
        try:
            cur = conn.execute(
                """INSERT INTO analysis_versions
                   (book_id, version_name, model_name, prompt_version,
                    analyzer_version, status)
                   VALUES (?, ?, ?, ?, ?, 'running')""",
                (book_id, version_name, model_name, prompt_version, analyzer_version),
            )
            self._commit(conn)
            return cur.lastrowid
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("create_analysis_version", exc) from exc

    def get_analysis_versions(self, book_id: str) -> list[dict]:
        return self._rows(
            "SELECT * FROM analysis_versions WHERE book_id = ? ORDER BY id DESC",
            (book_id,),
        )

    @atomic
    def set_version_status(self, version_id: int, status: str):
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE analysis_versions SET status = ? WHERE id = ?",
                (status, version_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("set_version_status", exc) from exc

    @atomic
    def set_book_current_version(self, book_id: str, version_id: int):
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE books SET current_analysis_version_id = ? WHERE id = ?",
                (version_id, book_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("set_book_current_version", exc) from exc

    def get_book_current_version(self, book_id: str) -> dict | None:
        return self._one(
            """SELECT v.* FROM books b
               JOIN analysis_versions v ON v.id = b.current_analysis_version_id
               WHERE b.id = ?""",
            (book_id,),
        )

    def get_analysis_results_by_version(
        self, book_id: str, version_id: int
    ) -> list[dict]:
        return self._rows(
            "SELECT * FROM analysis_results "
            "WHERE book_id = ? AND analysis_version_id = ? ORDER BY id",
            (book_id, version_id),
        )

    # ── legacy 身份 / 任务 / 尝试 / 有效结果（P1-02）─────────────────
    @atomic
    def ensure_book_identity(self, book_id: str) -> dict:
        """登记（或取回）书的 legacy 修订与冻结切块计划。"""
        from storage.identity import register_legacy_identity

        conn = self._connect()
        identity = register_legacy_identity(conn, book_id)
        self._commit(conn)
        return identity

    def get_book_identity(self, book_id: str) -> dict | None:
        return self._one(
            "SELECT current_revision_id, current_chunk_plan_id FROM books WHERE id = ?",
            (book_id,),
        )

    # ── 规范修订与映射（P2-02）────────────────────────────────────
    @atomic
    def sync_canonical_revision(
        self,
        book_id: str,
        document,
        source_hash: str | None = None,
        source_verified: int = 0,
    ) -> dict:
        """登记规范修订、结构并映射旧修订的人工数据（幂等）。"""
        conn = self._connect()
        try:
            result = revisions.sync_canonical_revision(
                conn,
                book_id,
                document,
                source_hash=source_hash,
                source_verified=source_verified,
            )
            self._commit(conn)
            return result
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("sync_canonical_revision", exc) from exc

    def list_revision_chapters(self, revision_id: str) -> list[dict]:
        return revisions.list_chapters(self._connect(), revision_id)

    def get_revision_chapter(self, revision_id: str, chapter_index: int) -> dict | None:
        return revisions.get_chapter(self._connect(), revision_id, chapter_index)

    def list_revision_pending(
        self, book_id: str, revision_id: str | None = None
    ) -> list[dict]:
        return revisions.list_pending(self._connect(), book_id, revision_id)

    @atomic
    def ensure_chunk_plan(self, book_id: str, revision_id: str, config: dict) -> dict:
        conn = self._connect()
        try:
            result = revisions.ensure_chunk_plan(conn, book_id, revision_id, config)
            self._commit(conn)
            return result
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("ensure_chunk_plan", exc) from exc

    @atomic
    def mark_stale_chunks(
        self,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        chunk_ids: list[str],
        reason: str,
    ) -> int:
        conn = self._connect()
        try:
            marked = revisions.mark_stale_chunks(
                conn, book_id, revision_id, chunk_plan_id, chunk_ids, reason
            )
            self._commit(conn)
            return marked
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("mark_stale_chunks", exc) from exc

    @atomic
    def clear_stale_chunks(
        self,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        chunk_ids: list[str],
    ) -> int:
        conn = self._connect()
        try:
            cleared = revisions.clear_stale_chunks(
                conn, book_id, revision_id, chunk_plan_id, chunk_ids
            )
            self._commit(conn)
            return cleared
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("clear_stale_chunks", exc) from exc

    def list_stale_chunks(
        self, book_id: str, revision_id: str, chunk_plan_id: str
    ) -> list[dict]:
        return revisions.list_stale_chunks(
            self._connect(), book_id, revision_id, chunk_plan_id
        )

    def get_reading_revision(self, book_id: str) -> dict | None:
        """读侧当前修订（reading_revision_id 优先，回退 current_revision_id）。"""
        return revisions.get_reading_revision(self._connect(), book_id)

    def get_revision_text(self, revision_id: str) -> str | None:
        return revisions.get_text(self._connect(), revision_id)

    def load_revision_speaker_map(
        self, book_id: str, revision_id: str, chapter_index: int
    ) -> dict:
        return revisions.load_speaker_map(
            self._connect(), book_id, revision_id, chapter_index
        )

    def list_override_bindings(self, book_id: str, revision_id: str) -> list[dict]:
        return revisions.list_override_bindings(self._connect(), book_id, revision_id)

    def get_revision(self, revision_id: str) -> dict | None:
        return self._one(
            "SELECT * FROM text_revisions WHERE revision_id = ?", (revision_id,)
        )

    def get_chunk_plan(self, chunk_plan_id: str) -> dict | None:
        return self._one(
            "SELECT * FROM chunk_plans WHERE chunk_plan_id = ?", (chunk_plan_id,)
        )

    @atomic
    def create_job(
        self,
        job_id: str,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        kind: str = "full",
        config_hash: str = "",
        segment_ids: list[str] | None = None,
        manual_revision: int = 0,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO analysis_jobs
                   (job_id, book_id, revision_id, chunk_plan_id, kind, state,
                    config_hash, segment_ids_json, manual_revision)
                   VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)""",
                (
                    job_id,
                    book_id,
                    revision_id,
                    chunk_plan_id,
                    kind,
                    config_hash,
                    json.dumps(list(segment_ids or []), ensure_ascii=False),
                    int(manual_revision),
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("create_job", exc) from exc

    def get_job(self, job_id: str) -> dict | None:
        return self._one("SELECT * FROM analysis_jobs WHERE job_id = ?", (job_id,))

    @atomic
    def update_job_state(
        self,
        job_id: str,
        state: str,
        cancel_seq: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        finished: bool = False,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """UPDATE analysis_jobs
                   SET state = ?,
                       cancel_seq = COALESCE(?, cancel_seq),
                       error_code = COALESCE(?, error_code),
                       error_message = COALESCE(?, error_message),
                       updated_at = datetime('now'),
                       finished_at = CASE WHEN ? THEN datetime('now') ELSE finished_at END
                   WHERE job_id = ?""",
                (
                    state,
                    cancel_seq,
                    error_code,
                    error_message,
                    1 if finished else 0,
                    job_id,
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_job_state", exc) from exc

    def list_jobs(self, book_id: str, limit: int = 20) -> list[dict]:
        return self._rows(
            "SELECT * FROM analysis_jobs WHERE book_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (book_id, limit),
        )

    @atomic
    def create_attempt(
        self,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        chunk_id: str,
        verdict: str,
        candidate_json: str = "{}",
        job_id: str | None = None,
        input_fingerprint: str = "",
        model_name: str = "",
        prompt_version: str = "",
        analyzer_version: str = "",
        error_code: str | None = None,
        budget_json: str = "",
    ) -> int:
        """追加一次尝试；attempt_no 在同块内自增，绝不覆盖历史。"""
        conn = self._connect()
        try:
            attempt_no = (
                conn.execute(
                    """SELECT COALESCE(MAX(attempt_no), 0) FROM analysis_attempts
                       WHERE book_id = ? AND revision_id = ? AND chunk_plan_id = ?
                         AND chunk_id = ?""",
                    (book_id, revision_id, chunk_plan_id, chunk_id),
                ).fetchone()[0]
                + 1
            )
            cursor = conn.execute(
                """INSERT INTO analysis_attempts
                   (job_id, book_id, revision_id, chunk_plan_id, chunk_id, attempt_no,
                    input_fingerprint, model_name, prompt_version, analyzer_version,
                    candidate_json, verdict, error_code, budget_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    book_id,
                    revision_id,
                    chunk_plan_id,
                    chunk_id,
                    attempt_no,
                    input_fingerprint,
                    model_name,
                    prompt_version,
                    analyzer_version,
                    candidate_json,
                    verdict,
                    error_code,
                    budget_json,
                ),
            )
            self._commit(conn)
            return int(cursor.lastrowid)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("create_attempt", exc) from exc

    def get_attempt(self, attempt_id: int) -> dict | None:
        return self._one(
            "SELECT * FROM analysis_attempts WHERE attempt_id = ?", (attempt_id,)
        )

    def list_attempts(
        self, book_id: str, chunk_id: str | None = None, limit: int = 50
    ) -> list[dict]:
        if chunk_id is None:
            return self._rows(
                "SELECT * FROM analysis_attempts WHERE book_id = ? "
                "ORDER BY attempt_id DESC LIMIT ?",
                (book_id, limit),
            )
        return self._rows(
            "SELECT * FROM analysis_attempts WHERE book_id = ? AND chunk_id = ? "
            "ORDER BY attempt_no DESC LIMIT ?",
            (book_id, chunk_id, limit),
        )

    @atomic
    def publish_effective(
        self,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        chunk_id: str,
        attempt_id: int,
    ) -> None:
        """把某个 attempt 设为该块的有效结果。

        只允许同一 (book, revision, plan, chunk) 的 attempt，且失败/陈旧结果不能
        成为有效结果——有效指针代表「现在读到的就是它」。
        """
        conn = self._connect()
        try:
            attempt = conn.execute(
                "SELECT book_id, revision_id, chunk_plan_id, chunk_id, verdict "
                "FROM analysis_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if attempt is None:
                raise ValueError(f"attempt 不存在：{attempt_id}")
            if (attempt[0], attempt[1], attempt[2], attempt[3]) != (
                book_id,
                revision_id,
                chunk_plan_id,
                chunk_id,
            ):
                raise ValueError(
                    "attempt 不属于目标块："
                    f"{attempt[:4]} != {(book_id, revision_id, chunk_plan_id, chunk_id)}"
                )
            if attempt[4] not in ("ok", "low_confidence"):
                raise ValueError(f"verdict={attempt[4]} 的尝试不能成为有效结果")
            conn.execute(
                """INSERT OR REPLACE INTO effective_chunk_results
                   (book_id, revision_id, chunk_plan_id, chunk_id, attempt_id, published_at)
                   VALUES (?, ?, ?, ?, ?, datetime('now'))""",
                (book_id, revision_id, chunk_plan_id, chunk_id, attempt_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            if isinstance(exc, ValueError):
                raise
            raise RepositoryWriteError("publish_effective", exc) from exc

    def get_effective_result(
        self, book_id: str, revision_id: str, chunk_plan_id: str, chunk_id: str
    ) -> dict | None:
        return self._one(
            """SELECT e.*, a.verdict, a.candidate_json
               FROM effective_chunk_results e
               LEFT JOIN analysis_attempts a ON a.attempt_id = e.attempt_id
               WHERE e.book_id = ? AND e.revision_id = ? AND e.chunk_plan_id = ?
                 AND e.chunk_id = ?""",
            (book_id, revision_id, chunk_plan_id, chunk_id),
        )

    def list_effective(
        self, book_id: str, revision_id: str, chunk_plan_id: str
    ) -> list[dict]:
        return self._rows(
            """SELECT e.*, a.verdict FROM effective_chunk_results e
               LEFT JOIN analysis_attempts a ON a.attempt_id = e.attempt_id
               WHERE e.book_id = ? AND e.revision_id = ? AND e.chunk_plan_id = ?
               ORDER BY e.chunk_id""",
            (book_id, revision_id, chunk_plan_id),
        )

    # ── 人工覆盖（P1-04）────────────────────────────────────────────
    SEGMENT_SPEAKER = "segment_speaker"
    CHARACTER_VOICE = "character_voice"

    def get_manual_revision(self, book_id: str) -> int:
        row = self._one(
            "SELECT manual_revision FROM books WHERE id = ?", (book_id,)
        )
        return int(row["manual_revision"]) if row and row["manual_revision"] else 0

    @atomic
    def bump_manual_revision(self, book_id: str) -> int:
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE books SET manual_revision = COALESCE(manual_revision, 0) + 1 "
                "WHERE id = ?",
                (book_id,),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("bump_manual_revision", exc) from exc
        return self.get_manual_revision(book_id)

    @atomic
    def save_manual_override(
        self,
        book_id: str,
        target_kind: str,
        target_id: str,
        value: dict,
        previous: dict | None,
        revision: int,
        source: str = "ui",
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """INSERT OR REPLACE INTO manual_overrides
                   (book_id, target_kind, target_id, value_json, previous_json,
                    revision, source, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (
                    book_id,
                    target_kind,
                    target_id,
                    json.dumps(value, ensure_ascii=False),
                    json.dumps(previous, ensure_ascii=False) if previous is not None else None,
                    revision,
                    source,
                ),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("save_manual_override", exc) from exc

    @atomic
    def delete_manual_override(
        self, book_id: str, target_kind: str, target_id: str
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "DELETE FROM manual_overrides "
                "WHERE book_id = ? AND target_kind = ? AND target_id = ?",
                (book_id, target_kind, target_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("delete_manual_override", exc) from exc

    def get_manual_override(
        self, book_id: str, target_kind: str, target_id: str
    ) -> dict | None:
        return self._one(
            "SELECT * FROM manual_overrides "
            "WHERE book_id = ? AND target_kind = ? AND target_id = ?",
            (book_id, target_kind, target_id),
        )

    def list_manual_overrides(
        self, book_id: str, target_kind: str | None = None
    ) -> list[dict]:
        if target_kind is None:
            return self._rows(
                "SELECT * FROM manual_overrides WHERE book_id = ? "
                "ORDER BY revision",
                (book_id,),
            )
        return self._rows(
            "SELECT * FROM manual_overrides WHERE book_id = ? AND target_kind = ? "
            "ORDER BY revision",
            (book_id, target_kind),
        )

    # ── 任务状态持久化（P1-05）──────────────────────────────────────
    JOB_ACTIVE_STATES = ("queued", "running", "cancelling")

    @atomic
    def update_job_progress(
        self,
        job_id: str,
        current: int | None = None,
        total: int | None = None,
        message: str | None = None,
        result_count: int | None = None,
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """UPDATE analysis_jobs SET
                       current = COALESCE(?, current),
                       total = COALESCE(?, total),
                       message = COALESCE(?, message),
                       result_count = COALESCE(?, result_count),
                       updated_at = datetime('now')
                   WHERE job_id = ?""",
                (current, total, message, result_count, job_id),
            )
            self._commit(conn)
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("update_job_progress", exc) from exc

    @atomic
    def request_job_cancel(self, job_id: str) -> int:
        """活动任务 -> cancelling 并递增取消序号；返回新序号，0 表示无可取消任务。

        取消是控制面写入：分析线程可能正在密集写库，这里对 "database is locked"
        做有限重试，避免用户点取消时直接拿到 500。
        """
        import time

        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT state, cancel_seq FROM analysis_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None or row[0] not in self.JOB_ACTIVE_STATES:
                return 0
            seq = int(row[1] or 0) + 1
            for attempt in range(6):
                try:
                    conn.execute(
                        "UPDATE analysis_jobs SET state = 'cancelling', cancel_seq = ?, "
                        "updated_at = datetime('now') WHERE job_id = ?",
                        (seq, job_id),
                    )
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc) or attempt == 5:
                        raise
                    time.sleep(0.1 * (attempt + 1))
            self._commit(conn)
            return seq
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("request_job_cancel", exc) from exc

    def get_job_cancel_seq(self, job_id: str) -> int:
        row = self._one(
            "SELECT cancel_seq FROM analysis_jobs WHERE job_id = ?", (job_id,)
        )
        return int(row["cancel_seq"] or 0) if row else 0

    def get_active_job(self) -> dict | None:
        placeholders = ",".join("?" for _ in self.JOB_ACTIVE_STATES)
        return self._one(
            f"SELECT * FROM analysis_jobs WHERE state IN ({placeholders}) "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            self.JOB_ACTIVE_STATES,
        )

    def get_latest_job(self, book_id: str | None = None) -> dict | None:
        if book_id is None:
            return self._one(
                "SELECT * FROM analysis_jobs ORDER BY created_at DESC, rowid DESC LIMIT 1"
            )
        return self._one(
            "SELECT * FROM analysis_jobs WHERE book_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (book_id,),
        )

    @atomic
    def mark_interrupted_jobs(self) -> list[str]:
        """进程异常退出后的非终态任务标 interrupted；不自动恢复。"""
        conn = self._connect()
        try:
            placeholders = ",".join("?" for _ in self.JOB_ACTIVE_STATES)
            rows = conn.execute(
                f"SELECT job_id FROM analysis_jobs WHERE state IN ({placeholders})",
                self.JOB_ACTIVE_STATES,
            ).fetchall()
            job_ids = [row[0] for row in rows]
            if job_ids:
                conn.execute(
                    "UPDATE analysis_jobs SET state = 'interrupted', "
                    "error_code = 'process-interrupted', "
                    "finished_at = datetime('now'), updated_at = datetime('now') "
                    f"WHERE state IN ({placeholders})",
                    self.JOB_ACTIVE_STATES,
                )
                self._commit(conn)
            return job_ids
        except Exception as exc:
            self._rollback(conn)
            raise RepositoryWriteError("mark_interrupted_jobs", exc) from exc
