# -*- coding: utf-8 -*-
"""章节视图构建服务（Web 端数据源，黄金对拍锁定）。

数据契约（§4，前后端共享）—— build_chapter_view 返回:

- 段落：paragraphs[].text；segments[] 坐标一律 **段内相对**（start/end 相对
  段落文本），kind=dialogue/narration。
- speaker 富化：dialogue 段按 **段内对白序号（dialogue-relative，从 0 起）**
  对齐归属；未分析/无归属返回 null —— 与 GUI 悬停「角色：未知」语义一致。
- chunks：逐段跑 tts_engine.segment_builder.build(segs, voice_map, 0) 后做段
  归属 (paraIndex,start,end)，坐标段内相对；voice/driver/voice_params 按
  speaker 从 voice_map/voice_meta 解析（镜像 GUI _attach_chunk_voice_meta）。

P2-03 读取路径：
- 书有规范修订（reading_revision_id 指向 canonical）时，章节视图只查本章的
  revision_chapters / revision_paragraphs / revision_segments，并用 revision_text
  切片重建段落文本；**不再打开原 TXT，也不扫全书 segments**。
- 没有规范修订的旧书保持 legacy 路径（解析原文），行为不变。
- 修订 ID 就是天然的缓存失效键：换解析器/换原文会得到新 revision_id。
"""
from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from services.analysis_service import parse_book_text
from text_processor.dialogue import DialogueSegment

from .deps import AppDeps, get_deps

_DEFAULT_DRIVER_ID = "edge-tts"

CANONICAL_KIND = "canonical"

#: 规范修订文本缓存（P4 性能）。规范修订内容不可变（revision_id 含内容指纹，
#: 换文本/解析器就是新修订），所以按 (库路径, 修订 ID) 缓存是安全的。
#: 没有它每次章节查询都要把整本规范文本读进内存并构造 Python 字符串：
#: 实测 11.1M 字 / 21.8 MB 小说单次 66 ms（占单章视图 81 ms 的八成）。
_TEXT_CACHE_MAX = 2
_text_cache: "OrderedDict[tuple[str, str], str]" = OrderedDict()
_text_cache_lock = threading.Lock()


def clear_revision_text_cache() -> None:
    """清空规范文本缓存（测试隔离与数据目录切换时使用）。"""
    with _text_cache_lock:
        _text_cache.clear()


#: 旧式（无规范修订）书的章节解析缓存（P6-01）。依据测量：20 万字旧式书
#: 单章视图 350-394 ms，几乎全部花在「每次重读文件 + 重新解析全书」上；
#: 章节结构只随文件本身变化，因此以 (绝对路径, mtime, 大小) 为键缓存。
_CHAPTER_CACHE_MAX = 2
_chapter_cache: "OrderedDict[tuple[str, float, int], list[dict]]" = OrderedDict()
_chapter_cache_lock = threading.Lock()


def clear_legacy_chapter_cache() -> None:
    """清空旧式书章节缓存（测试隔离与数据目录切换时使用）。"""
    with _chapter_cache_lock:
        _chapter_cache.clear()


def _load_legacy_chapters(filepath: str) -> list[dict]:
    """旧式书的章节结构：命中缓存就复用，未命中才读文件并解析。

    返回值是共享对象，调用方只读不改。
    """
    from text_processor.encoding import load

    stat = os.stat(filepath)
    key = (os.path.abspath(filepath), stat.st_mtime, stat.st_size)
    with _chapter_cache_lock:
        cached = _chapter_cache.get(key)
        if cached is not None:
            _chapter_cache.move_to_end(key)
            return cached
    chapters = parse_book_text(load(filepath))
    with _chapter_cache_lock:
        _chapter_cache[key] = chapters
        _chapter_cache.move_to_end(key)
        while len(_chapter_cache) > _CHAPTER_CACHE_MAX:
            _chapter_cache.popitem(last=False)
    return chapters


def _load_revision_text(repo, db_path: str, revision_id: str) -> str | None:
    """取规范修订全文：优先命中进程内缓存，未命中才查库并写入（LRU 2）。"""
    key = (db_path or "", revision_id)
    with _text_cache_lock:
        cached = _text_cache.get(key)
        if cached is not None:
            _text_cache.move_to_end(key)
            return cached
    text = repo.get_revision_text(revision_id)
    if text is not None:
        with _text_cache_lock:
            _text_cache[key] = text
            _text_cache.move_to_end(key)
            while len(_text_cache) > _TEXT_CACHE_MAX:
                _text_cache.popitem(last=False)
    return text


@dataclass
class BookData:
    """open_book 的结果：章节结构与音色上下文（GUI _open_book 语义）。"""

    book_id: str
    title: str
    chapters: list[dict]
    total_chapters: int
    voice_map: dict[str, str] = field(default_factory=dict)  # speaker -> voice_id
    voice_meta: dict[str, dict] = field(default_factory=dict)  # speaker -> meta
    position: tuple[int, int] = (0, 0)
    characters: list[dict] = field(default_factory=list)
    #: 读侧修订（规范修订才有值）；也是章节视图的缓存失效键。
    revision_id: str | None = None
    revision_kind: str = "legacy"


def _load_narrator_default(
    store, driver_manager, current_driver_id: str
) -> tuple[str, str, dict | None]:
    """镜像 main_window._get_narrator_default：settings 或驱动默认音色。

    Returns:
        (driver_id, voice_id, voice_params)。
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
    except (TypeError, json.JSONDecodeError):
        params = {}
    return driver_id, voice, (params or None) if isinstance(params, dict) else None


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

    def _open_repo(self):
        from storage.repository import AnalysisRepository

        return AnalysisRepository(self.store.db_path)

    # ── 打开书籍（读侧上下文）────────────────────────────────────
    def open_book(self, book_id: str) -> BookData:
        store = self.store
        book = store.get_book(book_id)
        if not book:
            raise FileNotFoundError(f"书籍不存在: {book_id}")

        voice_map, voice_meta = self._resolve_voice_map(book_id)
        position = store.get_position(book_id)
        characters = store.get_characters(book_id)

        repo = self._open_repo()
        try:
            revision = repo.get_reading_revision(book_id)
            if revision and revision.get("revision_kind") == CANONICAL_KIND:
                chapters = [
                    {"title": row["title"], "content": "", "paragraphs": []}
                    for row in repo.list_revision_chapters(revision["revision_id"])
                ]
                return BookData(
                    book_id=book_id,
                    title=book["title"],
                    chapters=chapters,
                    total_chapters=len(chapters),
                    voice_map=voice_map,
                    voice_meta=voice_meta,
                    position=position,
                    characters=characters,
                    revision_id=revision["revision_id"],
                    revision_kind=CANONICAL_KIND,
                )
            # legacy 书也带回读侧修订：DTO 要能显示“当前按哪个修订在读”
            reading_revision_id = (revision or {}).get("revision_id") or book.get(
                "current_revision_id"
            )
            reading_revision_kind = (revision or {}).get("revision_kind") or "legacy"
        finally:
            repo.close()

        filepath = book["filepath"]
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"书籍文件已丢失: {filepath}")

        chapters = _load_legacy_chapters(filepath)
        if not chapters:
            chapters = [{"title": "全文", "content": "", "paragraphs": []}]
        return BookData(
            book_id=book_id,
            title=book["title"],
            chapters=chapters,
            total_chapters=len(chapters),
            voice_map=voice_map,
            voice_meta=voice_meta,
            position=position,
            characters=characters,
            revision_id=reading_revision_id,
            revision_kind=reading_revision_kind,
        )

    # ── 章节列表（路由不再自己拼 DTO）────────────────────────────
    def build_chapter_list(self, book_id: str) -> dict[str, Any]:
        """章节列表 DTO：标题 + 当前位置 + 读侧修订（供前端显示修订不匹配）。"""
        data = self.open_book(book_id)
        return {
            "bookId": book_id,
            "totalChapters": data.total_chapters,
            "chapterIndex": data.position[0],
            "revisionId": data.revision_id,
            "revisionKind": data.revision_kind,
            "chapters": [
                {"index": index, "title": chapter["title"]}
                for index, chapter in enumerate(data.chapters)
            ],
        }

    # ── 章节视图 ─────────────────────────────────────────────────
    def chapter_titles(self, book_id: str) -> list[str]:
        return [c["title"] for c in self.open_book(book_id).chapters]

    def build_chapter_view(
        self, book_id: str, chapter_index: int
    ) -> dict[str, Any]:
        data = self.open_book(book_id)
        if data.revision_kind == CANONICAL_KIND and data.revision_id:
            return self._build_canonical_view(data, chapter_index)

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
                speaker_source: str | None = None
                if is_dialogue:
                    hit = speaker_map.get((para_idx, dialogue_run))
                    if hit is not None:
                        speaker = hit["name"] or None
                        speaker_id = hit["character_id"]
                        speaker_source = hit.get("source") or "ai"
                    dialogue_run += 1
                seg_items.append(
                    {
                        "start": seg["start"],
                        "end": seg["end"],
                        "kind": kind,
                        "speaker": speaker,
                        "speakerId": speaker_id,
                        "speakerSource": speaker_source,
                    }
                )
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
            "revisionId": data.revision_id,
            "revisionKind": data.revision_kind,
            "paragraphs": paragraph_items,
            "chunks": chunks,
        }

    # ── 规范修订：只查本章 ───────────────────────────────────────
    def _build_canonical_view(self, data: BookData, chapter_index: int) -> dict[str, Any]:
        revision_id = data.revision_id
        repo = self._open_repo()
        try:
            text = _load_revision_text(repo, self.store.db_path, revision_id)
            if text is None:
                raise FileNotFoundError(
                    f"规范修订缺少文本: {revision_id}（不应回退到原 TXT）"
                )
            structure = repo.get_revision_chapter(revision_id, chapter_index)
            if structure is None:
                raise IndexError(
                    f"章节越界: {chapter_index} (共 {len(data.chapters)} 章)"
                )
            speaker_map = repo.load_revision_speaker_map(
                data.book_id, revision_id, chapter_index
            )
            names: dict[int, str | None] = {}

            def name_of(character_id: int) -> str | None:
                if character_id not in names:
                    character = repo.get_character(character_id)
                    names[character_id] = (
                        (character.get("canonical_name") or character.get("name") or "")
                        if character
                        else ""
                    ) or None
                return names[character_id]
        finally:
            repo.close()

        chapter = structure["chapter"]
        by_para: dict[int, list[dict]] = {}
        for segment in structure["segments"]:
            by_para.setdefault(segment["para_index"], []).append(segment)

        paragraph_items: list[dict] = []
        enriched_paragraph_segs: list[list[DialogueSegment]] = []
        for paragraph in structure["paragraphs"]:
            para_index = paragraph["para_index"]
            para_start = paragraph["start_offset"]
            para_text = text[para_start : paragraph["end_offset"]]
            seg_items: list[dict] = []
            enriched: list[DialogueSegment] = []
            for segment in by_para.get(para_index, []):
                is_dialogue = segment["segment_kind"] == "dialogue"
                start = segment["start_offset"] - para_start
                end = segment["end_offset"] - para_start
                speaker: str | None = None
                speaker_id: int | None = None
                speaker_source: str | None = None
                if is_dialogue:
                    hit = speaker_map.get((para_index, segment["span_index"]))
                    if hit is not None:
                        speaker_id = hit["character_id"]
                        speaker = name_of(speaker_id)
                        speaker_source = hit.get("source") or "ai"
                seg_items.append(
                    {
                        "start": start,
                        "end": end,
                        "kind": segment["segment_kind"],
                        "speaker": speaker,
                        "speakerId": speaker_id,
                        "speakerSource": speaker_source,
                    }
                )
                enriched.append(
                    DialogueSegment(
                        text=segment["text"],
                        start=start,
                        end=end,
                        is_dialogue=is_dialogue,
                        speaker=speaker if is_dialogue else None,
                    )
                )
            paragraph_items.append(
                {"paraIndex": para_index, "text": para_text, "segments": seg_items}
            )
            enriched_paragraph_segs.append(enriched)

        chunks = self._build_chunks(
            enriched_paragraph_segs,
            data.voice_map,
            data.voice_meta,
        )
        return {
            "bookId": data.book_id,
            "chapterIndex": chapter_index,
            "title": chapter["title"],
            "totalChapters": len(data.chapters),
            "revisionId": data.revision_id,
            "revisionKind": data.revision_kind,
            "paragraphs": paragraph_items,
            "chunks": chunks,
        }

    # ── speaker 富化（legacy 路径）──────────────────────────────
    def _load_speaker_map(self, book_id: str, chapter_index: int) -> dict:
        """当前章 dialogue 段 → 归属：(para_index, dialogue_relative) → info。

        DB 的 span_index 为段内对白序号（旁白记 -1，不入 map）。
        与 GUI _load_speaker_map 一致从 segments join characters 取显示名
        （canonical_name 优先）。未分析/查询失败返回空 dict。
        """
        try:
            repo = self._open_repo()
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
                    out[(r["para_index"], r["span_index"])] = {
                        **names[cid],
                        "source": r.get("speaker_source") or "ai",
                    }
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
        narrator_meta = voice_meta.get("_narrator_", {})
        chunks: list[dict] = []
        index = 0
        for para_idx, segs in enumerate(paragraph_segments):
            if not segs:
                continue
            para_chunks = build(segs, voice_map, char_offset=0)
            for c in para_chunks:
                meta = voice_meta.get(c.speaker) or narrator_meta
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
