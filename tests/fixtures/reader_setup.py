# -*- coding: utf-8 -*-
"""确定性构造「已分析书籍」DB 状态（capture 与 tests/server 共用）。

复刻 GUI 分析完成后的库状态：books/chapters/segments 已 sync、
characters 已建、voice_map 已配（含各角色音色）、段级 speaker 归属已写。
不依赖 LLM；归属直接取 tests.fixtures.test_novel_a 的 GROUND_TRUTH，
角色音色使用固定的确定性映射。
"""
from __future__ import annotations

import os

from tests.fixtures.test_novel_a import (
    CHARACTERS,
    CHAPTERS,
    FULL_TEXT,
    GROUND_TRUTH,
)

# 固定音色映射：fixture 角色显示名 → (voice_id, driver)
FIXED_VOICES: dict[str, tuple[str, str]] = {
    "李耀": ("zh-CN-YunxiNeural", "edge-tts"),
    "丁铃铛": ("zh-CN-XiaoyiNeural", "edge-tts"),
    "张三": ("zh-CN-YunjianNeural", "edge-tts"),
    "李四": ("zh-CN-YunxiaNeural", "edge-tts"),
    "铁柱": ("zh-CN-YunfengNeural", "edge-tts"),
    "玄真长老": ("zh-CN-YunyangNeural", "edge-tts"),
}

# 黄金覆盖的章节索引（0=第一章，1=第二章，99=第一百章）
GOLDEN_CHAPTER_INDEXES = (0, 1, 99)

BOOK_ID = "fixture-book"
BOOK_TITLE = "测试小说A"


def write_novel_file(directory: str, book_id: str = BOOK_ID) -> str:
    path = os.path.join(directory, f"{book_id}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(FULL_TEXT)
    return path


def seed_analyzed_store(db_path: str, directory: str) -> dict:
    """建库 + 导入 fixture 小说 + sync 结构 + 归属/音色，返回共享上下文。"""
    from character_engine.character_store import CharacterStore
    from services.analysis_service import parse_book_text
    from storage.repository import AnalysisRepository

    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)

    filepath = write_novel_file(directory)
    store.add_book(BOOK_ID, BOOK_TITLE, filepath)
    chapters = parse_book_text(FULL_TEXT)
    repo.sync_book_structure(BOOK_ID, chapters)

    # 段级 speaker 归属：按章节标题 + 对白文本精确命中（避免序号漂移）
    rows_by_chapter = {}
    for ch_row in repo.get_chapters(BOOK_ID):
        rows_by_chapter[ch_row["chapter_index"]] = {
            r["text"]: r for r in repo.get_segments_by_chapter(ch_row["id"])
        }
    char_id_by_name: dict[str, int] = {}
    for gt in GROUND_TRUTH:
        ch_index = next(
            i
            for i, c in enumerate(CHAPTERS)
            if c.title == gt.chapter
        )
        row = rows_by_chapter[ch_index].get(gt.text)
        if row is None or row["type"] != "dialogue":
            continue
        name = CHARACTERS[gt.character_id]
        if name not in char_id_by_name:
            char_id_by_name[name] = repo.get_or_create_character(
                BOOK_ID, name, canonical_name=name
            )
        repo.update_segment_attribution(
            row["id"], char_id_by_name[name], source=""
        )

    # voice_map：GUI 分析完成后 save_voice_map 的确定性等价物
    voice_map: dict[str, dict] = {}
    for name, (voice_id, driver) in FIXED_VOICES.items():
        voice_map[name] = {
            "voice_id": voice_id,
            "driver": driver,
            "voice_params": None,
        }
    store.save_voice_map(BOOK_ID, voice_map)

    return {
        "store": store,
        "repo": repo,
        "db_path": db_path,
        "filepath": filepath,
        "book_id": BOOK_ID,
        "chapters": chapters,
    }
