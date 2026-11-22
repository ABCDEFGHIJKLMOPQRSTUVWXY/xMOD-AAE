# -*- coding: utf-8 -*-
"""章节视图构建服务（Web 端数据源，黄金对拍锁定）。

数据契约（§4，前后端共享）—— ``build_chapter_view`` 返回:

- 段落：``paragraphs[].text`` 来自 :func:`services.analysis_service.parse_book_text`
  （与 GUI ``_open_book`` 等价，CRLF 已归一化）；``segments[]`` 坐标一律
  **段内相对**（start/end 相对段落文本），kind=dialogue/narration。
- speaker 富化：dialogue 段按 **段内对白序号（dialogue-relative，从 0 起）**
  对齐 V2 落库的 ``segments.speaker_id``（join characters 显示名）；
  未分析/无归属返回 null —— 与 GUI 悬停「角色：未知」语义一致。
- chunks：逐段跑 ``tts_engine.segment_builder.build(segs, voice_map, 0)``
  后做段归属 (paraIndex,start,end)，坐标段内相对；voice/driver/voice_params
  按 speaker 从 voice_map/voice_meta 解析（镜像 GUI ``_attach_chunk_voice_meta``）。

偏移对齐依据：``extract_spans`` 经 ``_validate_segments`` 保证分段文本
拼接 == 段落原文，故段内偏移对原文与对「分段重建文本」一致（不变量由
tests/server/test_reader_service.py 断言）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from services.analysis_service import parse_book_text
from text_processor.dialogue import DialogueSegment

from .deps import AppDeps, get_deps

_DEFAULT_DRIVER_ID = "edge-tts"


@dataclass
class BookData:
    """open_book 的结果：解析后的章节结构与音色上下文（GUI _open_book 语义）。"""

    book_id: str
    title: str
    chapters: list[dict]
    total_chapters: int
    voice_map: dict[str, str] = field(default_factory=dict)  # speaker -> voice_id
    voice_meta: dict[str, dict] = field(default_factory=dict)  # speaker -> meta
    position: tuple[int, int] = (0, 0)
    characters: list[dict] = field(default_factory=list)


def _load_narrator_default(
    store, driver_manager, current_driver_id: str
) -> tuple[str, str, dict | None]:
    """镜像 main_window._get_narrator_default：settings 或驱动默认音色。

    Returns:
        ``(driver_id, voice_id, voice_params)``。
    """
    driver_id = store.get_setting("narrator_driver", "")
    driver = driver_manager.get_driver(driver_id)
    if driver is None:
        driver = driver_manager.get_driver(current_driver_id)
    driver_id = driver.id
    voice = store.get_setting("narrator_voice", "")
    voices = driver.get_voices() if hasattr(driver, "get_voices") else []
    if not any(v.get("name") == voice for v in voices):
        voice = driver.get_default_narrator_voice()
    try:
        params = json.loads(
            store.get_setting("narrator_voice_params", "{}") or "{}"
        )
    except json.JSONDecodeError:
        params = {}
    return driver_id, voice, (params or None)


def _current_driver_id(store) -> str:
    return store.get_setting("tts_driver", _DEFAULT_DRIVER_ID) or _DEFAULT_DRIVER_ID


class ReaderService:
    """无状态构建章节视图；store/driver_manager 取自 AppDeps 单例。"""

    def __init__(self, deps: AppDeps | None = None) -> None:
        self._deps = deps or get_deps()

    @property
    def store(self):
        return self._deps.store

    @property
    def driver_manager(self):
        return self._deps.driver_manager

    @property
    def current_driver_id(self) -> str:
        return getattr(self._deps, "current_driver_id", "") or _current_driver_id(
            self.store
        )

    # ── 打开书籍（GUI _open_book 的读侧镜像）────────────────────
    def open_book(self, book_id: str) -> BookData:
        store = self.store
        book = store.get_book(book_id)
        if not book:
            raise FileNotFoundError(f"书籍不存在: {book_id}")
        filepath = book["filepath"]
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"书籍文件已丢失: {filepath}")

        from text_processor.encoding import load

        chapters = parse_book_text(load(filepath))
        if not chapters:
            chapters = [{"title": "全文", "content": "", "paragraphs": []}]

        voice_map, voice_meta = self._resolve_voice_map(book_id)
        position = store.get_position(book_id)
        characters = store.get_characters(book_id)
        return BookData(
            book_id=book_id,
            title=book["title"],
            chapters=chapters,
            total_chapters=len(chapters),
            voice_map=voice_map,
            voice_meta=voice_meta,
            position=position,
            characters=characters,
        )

    # ── 章节视图 ─────────────────────────────────────────────────
    def chapter_titles(self, book_id: str) -> list[str]:
        return [c["title"] for c in self.open_book(book_id).chapters]

    def build_chapter_view(
        self, book_id: str, chapter_index: int
    ) -> dict[str, Any]:
        data = self.open_book(book_id)
        if chapter_index < 0 or chapter_index >= len(data.chapters):
            raise IndexError(
                f"章节越界: {chapter_index} (共 {len(data.chapters)} 章)"
            )
        chapter = data.chapters[chapter_index]
        paragraphs = chapter.get("paragraphs", [])
        speaker_map = self._load_speaker_map(book_id, chapter_index)

        paragraph_items: list[dict] = []
        enriched_paragraph_segs: list[list[DialogueSegment]] = []
        for para_idx, para in enumerate(paragraphs):
            seg_items: list[dict] = []
            enriched: list[DialogueSegment] = []
            dialogue_run = 0
            for seg in para.get("segments", []):
                is_dialogue = bool(seg.get("is_dialogue"))
                kind = "dialogue" if is_dialogue else "narration"
                speaker: str | None = None
                speaker_id: int | None = None
                if is_dialogue:
                    hit = speaker_map.get((para_idx, dialogue_run))
                    if hit is not None:
                        speaker = hit["name"] or None
                        speaker_id = hit["character_id"]
                    dialogue_run += 1
                seg_items.append(
                    {
                        "start": seg["start"],
                        "end": seg["end"],
                        "kind": kind,
                        "speaker": speaker,
                        "speakerId": speaker_id,
                    }
                )
                # build() 需要 dialogue 段带 speaker 名才能按角色选音色
                enriched.append(
                    DialogueSegment(
                        text=seg["text"],
                        start=seg["start"],
                        end=seg["end"],
                        is_dialogue=is_dialogue,
                        speaker=speaker if is_dialogue else None,
                    )
                )
            paragraph_items.append(
                {"paraIndex": para_idx, "text": para["text"], "segments": seg_items}
            )
            enriched_paragraph_segs.append(enriched)

        chunks = self._build_chunks(
            enriched_paragraph_segs,
            data.voice_map,
            data.voice_meta,
        )
        return {
            "bookId": book_id,
            "chapterIndex": chapter_index,
            "title": chapter["title"],
            "totalChapters": len(data.chapters),
            "paragraphs": paragraph_items,
            "chunks": chunks,
        }

    # ── speaker 富化（镜像 _load_speaker_map）────────────────────
    def _load_speaker_map(self, book_id: str, chapter_index: int) -> dict:
        """当前章 dialogue 段 → 归属：(para_index, dialogue_relative) → info。

        DB 的 ``span_index`` 为段内对白序号（旁白记 -1，不入 map）。
        与 GUI ``_load_speaker_map`` 一致从 segments join characters 取
        显示名（canonical_name 优先）。未分析/查询失败返回空 dict。
        """
        try:
            from storage.repository import AnalysisRepository

            repo = AnalysisRepository(self.store.db_path)
            try:
                ch_row = repo.get_chapter_by_index(book_id, chapter_index)
                if not ch_row:
                    return {}
                names: dict[int, dict] = {}
                out: dict = {}
                for r in repo.get_segments_by_chapter(ch_row["id"]):
                    if r.get("type") != "dialogue" or r.get("speaker_id") is None:
                        continue
                    cid = r["speaker_id"]
                    if cid not in names:
                        char = repo.get_character(cid)
                        names[cid] = {
                            "name": (
                                (char.get("canonical_name") or char.get("name") or "")
                                if char
                                else ""
                            ),
                            "character_id": cid,
                        }
                    out[(r["para_index"], r["span_index"])] = names[cid]
                return out
            finally:
                repo.close()
        except Exception:
            return {}

    # ── 音色上下文（镜像 GUI _open_book 289-302 / voice_meta 语义）──
    def _resolve_voice_map(
        self, book_id: str
    ) -> tuple[dict[str, str], dict[str, dict]]:
        store = self.store
        driver_id, voice, params = _load_narrator_default(
            store, self.driver_manager, self.current_driver_id
        )
        voice_map: dict[str, str] = {"_narrator_": voice}
        voice_meta: dict[str, dict] = {
            "_narrator_": {"driver": driver_id, "voice_params": params}
        }
        for speaker, entry in store.get_voice_map(book_id).items():
            if speaker == "_narrator_":
                continue
            voice_map[speaker] = entry["voice_id"]
            voice_meta[speaker] = {
                "driver": entry["driver"],
                "voice_params": entry.get("voice_params") or None,
            }
        return voice_map, voice_meta

    # ── chunks（逐段 build + 段归属；镜像 _start_chapter_playback）──
    def _build_chunks(
        self,
        paragraph_segments: list[list[DialogueSegment]],
        voice_map: dict[str, str],
        voice_meta: dict[str, dict],
    ) -> list[dict]:
        from tts_engine.segment_builder import build

        default_driver = self.current_driver_id
        chunks: list[dict] = []
        index = 0
        for para_idx, segs in enumerate(paragraph_segments):
            if not segs:
                continue
            para_chunks = build(segs, voice_map, char_offset=0)
            for c in para_chunks:
                meta = voice_meta.get(c.speaker) or {}
                driver = meta.get("driver") or default_driver
                chunks.append(
                    {
                        "index": index,
                        "paraIndex": para_idx,
                        "start": c.char_start,
                        "end": c.char_end,
                        "text": c.text,
                        "driver": driver,
                        "voiceId": c.voice_id,
                        "voiceParams": meta.get("voice_params") or None,
                    }
                )
                index += 1
        return chunks
