# -*- coding: utf-8 -*-
"""M1 验收：V2 存储层（建表、旧库升级、幂等迁移、CRUD、偏移落库）。"""
import re
import sqlite3

import pytest

from analysis_pipeline.models import (
    AnalysisResult,
    MemoryItem,
    NarrativeState,
    SceneInfo,
    SpeakerAssignment,
)
from character_engine.character_store import CharacterStore
from storage.migrations import CURRENT_VERSION, migrate
from storage.repository import AnalysisRepository
from text_processor.chapter import split as split_chapters
from text_processor.dialogue import extract_spans
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH

V2_TABLES = {
    "chapters",
    "segments",
    "scenes",
    "scene_characters",
    "character_aliases",
    "character_states",
    "relationships",
    "narrative_states",
    "analysis_results",
    "processing_history",
    "memory_items",
    "analysis_versions",
}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _build_old_v1_db(db_path: str):
    """手工构造无 V2 痕迹的旧版 V1 库。"""
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE books (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            filepath TEXT NOT NULL,
            position TEXT DEFAULT '0,0',
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id TEXT NOT NULL,
            name TEXT NOT NULL,
            gender TEXT DEFAULT '未知',
            age_group TEXT DEFAULT '未知',
            personality TEXT DEFAULT '[]',
            role_type TEXT DEFAULT '未知',
            speaking_style TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            voice_id TEXT DEFAULT '',
            profile_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
        );
        CREATE TABLE voice_map (
            book_id TEXT NOT NULL,
            speaker_name TEXT NOT NULL,
            voice_id TEXT NOT NULL,
            PRIMARY KEY (book_id, speaker_name),
            FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
        );
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT DEFAULT ''
        );
        """
    )
    conn.executemany(
        "INSERT INTO books (id, title, filepath) VALUES (?, ?, ?)",
        [("b1", "旧书", "C:/old.txt"), ("b2", "旧书二", "C:/old2.txt")],
    )
    conn.executemany(
        "INSERT INTO characters (book_id, name, role_type, voice_id) VALUES (?, ?, ?, ?)",
        [("b1", "李耀", "主角", "voice-1"), ("b1", "丁铃铛", "配角", "voice-2")],
    )
    conn.executemany(
        "INSERT INTO voice_map (book_id, speaker_name, voice_id) VALUES (?, ?, ?)",
        [("b1", "李耀", "voice-1"), ("b1", "_narrator_", "voice-n")],
    )
    conn.execute("INSERT INTO settings (key, value) VALUES ('narrator_voice', 'zh-CN-XiaoxiaoNeural')")
    conn.commit()
    conn.close()


def _parse_book(text: str) -> list[dict]:
    """V1 语义的章节/段落/分段解析（main_window._open_book 等价）。"""
    para_split_re = re.compile(r"\n\s*\n")
    chapters: list[dict] = []
    for title, content in split_chapters(text):
        paragraphs = []
        for raw_p in para_split_re.split(content):
            stripped = raw_p.strip()
            if len(stripped) >= 5:
                segs = extract_spans(stripped)
                paragraphs.append(
                    {
                        "text": stripped,
                        "segments": [
                            {
                                "text": s.text,
                                "start": s.start,
                                "end": s.end,
                                "is_dialogue": s.is_dialogue,
                                "speaker": s.speaker,
                            }
                            for s in segs
                        ],
                    }
                )
        chapters.append({"title": title, "content": content, "paragraphs": paragraphs})
    return chapters


@pytest.fixture
def store(tmp_path):
    store = CharacterStore(str(tmp_path / "store.db"))
    store.init_db()
    yield store
    store.close()


@pytest.fixture
def repo(tmp_path):
    repo = AnalysisRepository(str(tmp_path / "store.db"))
    yield repo
    repo.close()


def test_new_db_creates_all_tables(store, tmp_path):
    conn = sqlite3.connect(str(tmp_path / "store.db"))
    conn.row_factory = sqlite3.Row
    tables = _table_names(conn)
    for table in V2_TABLES:
        assert table in tables, f"缺少 V2 表: {table}"
    for table in ("books", "characters", "voice_map", "settings"):
        assert table in tables
    # 新列
    assert "current_analysis_version_id" in _column_names(conn, "books")
    for col in (
        "canonical_name",
        "first_seen",
        "last_seen",
        "appearance_count",
        "status",
        "pinned",
    ):
        assert col in _column_names(conn, "characters"), f"characters 缺列 {col}"
    assert "character_id" in _column_names(conn, "voice_map")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == CURRENT_VERSION
    conn.close()


def test_old_v1_db_upgrade_preserves_data(tmp_path):
    db_path = str(tmp_path / "old.db")
    _build_old_v1_db(db_path)
    store = CharacterStore(db_path)
    store.init_db()

    books = store.get_books()
    assert {b["title"] for b in books} == {"旧书", "旧书二"}
    assert store.get_voice_map("b1")["李耀"]["voice_id"] == "voice-1"
    assert store.get_voice_map("b1")["_narrator_"]["voice_id"] == "voice-n"
    chars = store.get_characters("b1")
    assert {c["name"] for c in chars} == {"李耀", "丁铃铛"}
    assert store.get_setting("narrator_voice") == "zh-CN-XiaoxiaoNeural"

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    assert "current_analysis_version_id" in _column_names(conn, "books")
    assert "character_id" in _column_names(conn, "voice_map")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION
    conn.close()
    store.close()


def test_migration_idempotent(tmp_path):
    db_path = str(tmp_path / "idem.db")
    _build_old_v1_db(db_path)
    store = CharacterStore(db_path)
    store.init_db()
    store.init_db()  # 重复 init
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION
    migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION
    # 数据仍在
    assert conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM voice_map").fetchone()[0] == 2
    conn.close()
    store.close()


def test_sync_book_structure_offsets(repo, store, test_novel):
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    chapters = _parse_book(test_novel)
    chapter_ids = repo.sync_book_structure("n1", chapters)

    assert len(chapter_ids) == len(chapters) == 100
    stored = repo.get_chapters("n1")
    assert len(stored) == 100
    assert stored[0]["title"] == "第一章 归乡"
    assert stored[0]["start_offset"] == 0

    # 全书偏移连续：每段 global 区间还原原文
    segments = repo.get_segments("n1")
    assert segments, "解析后应有分段"
    prev_end = -1
    for seg in segments:
        assert seg["global_start"] < seg["global_end"]
        assert seg["global_start"] >= prev_end
        prev_end = seg["global_end"]
        assert test_novel[seg["global_start"] : seg["global_end"]] == seg["text"], (
            f"偏移错位: {seg['text'][:20]!r} @ {seg['global_start']}"
        )

    # 对话分段数 ≥ ground truth 数
    dialogues = repo.get_dialogue_segments("n1")
    assert len(dialogues) >= len(GROUND_TRUTH)

    # 重复 sync 幂等（重解析替换）
    repo.sync_book_structure("n1", chapters)
    assert len(repo.get_segments("n1")) == len(segments)


def test_sync_book_structure_preserves_attribution(repo, store, test_novel):
    """S1 回归：重解析（续跑/重分析前的 sync）保留既有 speaker_id/scene_id。"""
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    chapters = _parse_book(test_novel)
    repo.sync_book_structure("n1", chapters)

    seg = repo.resolve_segment("n1", "ch0:p2:s0")
    assert seg is not None
    cid = repo.get_or_create_character("n1", "张三", canonical_name="张三")
    scene = SceneInfo(
        book_id="n1",
        chapter_id=seg["chapter_id"],
        chapter_index=0,
        scene_index=0,
        start_offset=0,
        end_offset=len(test_novel),
        location="村口",
    )
    scene_id = repo.save_scene(scene)
    repo.update_segment_attribution(seg["id"], cid, scene_id)

    # 模拟续跑：整书结构重建，但已完成 chunk 的结果保留
    repo.sync_book_structure("n1", chapters)

    again = repo.resolve_segment("n1", "ch0:p2:s0")
    assert again is not None, "重解析后应仍可定位同一段"
    assert again["speaker_id"] == cid, "重解析后 speaker_id 应保留"
    assert again["scene_id"] == scene_id, "重解析后 scene_id 应保留"


def test_scene_characters_roundtrip_and_resolution(repo, store, test_novel):
    """schema v3：场景在场角色可落库、可回填 character_id、可读回。"""
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    chapters = _parse_book(test_novel)
    repo.sync_book_structure("n1", chapters)

    seg = repo.resolve_segment("n1", "ch0:p2:s0")
    scene_id = repo.save_scene(
        SceneInfo(
            book_id="n1",
            chapter_id=seg["chapter_id"],
            chapter_index=0,
            scene_index=0,
            start_offset=0,
            end_offset=len(test_novel),
            location="村口",
        )
    )
    cid = repo.get_or_create_character("n1", "李耀", canonical_name="李耀")
    # 一个已入库角色 + 一个尚未解析的称呼
    repo.replace_scene_characters(scene_id, ["李耀", "陌生称呼"])
    rows = repo.get_scene_characters(scene_id)
    assert [r["name"] for r in rows] == ["李耀", "陌生称呼"]
    assert all(r["character_id"] is None for r in rows), "回填前不得凭空关联"

    repo.link_scene_characters(scene_id, "n1")
    linked = {r["name"]: r["character_id"] for r in repo.get_scene_characters(scene_id)}
    assert linked["李耀"] == cid, "已入库角色应被回填 character_id"
    assert linked["陌生称呼"] is None, "未解析称呼保持 NULL，不强行建角色"

    # 幂等：重复替换不留残余
    repo.replace_scene_characters(scene_id, ["李耀"])
    assert [r["name"] for r in repo.get_scene_characters(scene_id)] == ["李耀"]


def test_scene_characters_survive_reparse_and_are_book_scoped(repo, store, test_novel):
    """重解析（打开书籍即触发）不得丢场景在场角色；跨书同名角色不得串。"""
    store.add_book("n1", "书一", "/tmp/a.txt")
    chapters = _parse_book(test_novel)
    repo.sync_book_structure("n1", chapters)

    seg = repo.resolve_segment("n1", "ch0:p2:s0")
    scene_id = repo.save_scene(
        SceneInfo(
            book_id="n1", chapter_id=seg["chapter_id"], chapter_index=0,
            scene_index=0, start_offset=0, end_offset=len(test_novel),
        )
    )
    n1_char = repo.get_or_create_character("n1", "张三", canonical_name="张三")
    repo.replace_scene_characters(scene_id, ["张三"])
    repo.link_scene_characters(scene_id, "n1")

    # 另一本书里的同名角色
    store.add_book("n2", "书二", "/tmp/b.txt")
    repo.sync_book_structure("n2", chapters)
    repo.get_or_create_character("n2", "张三", canonical_name="张三")

    repo.sync_book_structure("n1", chapters)  # 重解析
    rows = repo.get_scene_characters(scene_id)
    assert [r["name"] for r in rows] == ["张三"], "重解析后场景角色不应丢失"
    assert rows[0]["character_id"] == n1_char, "不得关联到其他书的同名角色"


def test_repository_character_alias(repo, store):
    store.add_book("b1", "书", "/tmp/b.txt")
    cid1 = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    cid2 = repo.get_or_create_character("b1", "李耀")
    assert cid1 == cid2, "同名角色应复用"
    assert repo.get_character(cid1)["status"] == "active"
    assert repo.get_character(cid1)["canonical_name"] == "李耀"

    repo.add_alias(cid1, "李师兄", alias_type="称呼", confidence=0.9, source="chunk-1")
    repo.add_alias(cid1, "少年", alias_type="外貌", confidence=0.7)
    assert repo.get_alias("b1", "李师兄")["character_id"] == cid1
    assert repo.get_alias("b1", "少年")["canonical_name"] == "李耀"
    assert repo.get_alias("b1", "不存在") is None

    repo.update_character(cid1, appearance_count=3, pinned=1)
    assert repo.get_character(cid1)["appearance_count"] == 3
    assert repo.get_character(cid1)["pinned"] == 1


def test_repository_scene_narrative_result_history(repo, store):
    store.add_book("b1", "书", "/tmp/b.txt")
    chapters = repo.sync_book_structure("b1", _parse_book(FULL_TEXT))
    ch0 = chapters[0]

    scene = SceneInfo(
        book_id="b1",
        chapter_id=ch0,
        chapter_index=0,
        scene_index=0,
        start_offset=0,
        end_offset=100,
        location="村口",
        time_context="傍晚",
        summary="归乡",
        confidence=0.9,
    )
    scene_id = repo.save_scene(scene)
    assert scene_id > 0
    scenes = repo.get_scenes("b1")
    assert len(scenes) == 1
    assert repo.get_scene_by_offset("b1", 10)["id"] == scene_id
    assert repo.get_scene_by_offset("b1", 9999) is None

    state = NarrativeState(
        current_chapter=0,
        current_scene_id=scene_id,
        active_characters=[1, 2],
        major_events=["归乡"],
        recent_summary="李耀回到村口",
    )
    repo.save_narrative_state("b1", "chunk-1", state)
    latest = repo.get_latest_narrative_state("b1")
    assert latest is not None
    assert "归乡" in latest["state_json"]

    result = AnalysisResult(
        chunk_id="chunk-1",
        block_summary="测试",
        dialogues=[SpeakerAssignment(segment_id="ch0:p1:s0", speaker_name="张三", confidence=0.9)],
    )
    repo.save_analysis_result("b1", "chunk-1", result)
    saved = repo.get_analysis_result("b1", "chunk-1")
    assert saved["status"] == "ok"
    assert "张三" in saved["result_json"]
    assert repo.get_processed_chunks("b1") == {"chunk-1"}

    h1 = repo.start_stage("b1", "chunk-1", "analyze")
    repo.finish_stage(h1, status="done")
    h2 = repo.start_stage("b1", "chunk-1", "validate")
    repo.finish_stage(h2, status="failed", error_message="json 非法")
    history = repo.get_processing_history("b1", "chunk-1")
    assert [h["status"] for h in history] == ["done", "failed"]
    assert history[1]["error_message"] == "json 非法"


def test_repository_segment_resolve_and_attribution(repo, store, test_novel):
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    repo.sync_book_structure("n1", _parse_book(test_novel))

    # 解析输出含标题行段落（para 0），正文第 1 段为 para 1：
    # ch0:p2:s0 = 张三远远望见…段内的首个对白
    seg = repo.resolve_segment("n1", "ch0:p2:s0")
    assert seg is not None, "应能按 segment_id 解析到正文首段的对白分段"
    assert seg["text"] == "是他回来了。"

    cid = repo.get_or_create_character("n1", "张三")
    repo.update_segment_attribution(seg["id"], cid)
    updated = repo.get_segments("n1")
    target = [s for s in updated if s["id"] == seg["id"]][0]
    assert target["speaker_id"] == cid

    assert repo.resolve_segment("n1", "ch999:p0:s0") is None
    assert repo.resolve_segment("n1", "坏格式") is None


def test_repository_memory_and_versions(repo, store):
    store.add_book("b1", "书", "/tmp/b.txt")
    item = MemoryItem(
        book_id="b1",
        item_type="fact",
        entity_id="char_001",
        content="李耀是主角",
        priority=10,
        last_used_chunk=5,
        status="active",
    )
    repo.upsert_memory_item(item)
    items = repo.get_memory_items("b1", status="active")
    assert len(items) == 1 and items[0]["content"] == "李耀是主角"

    item.item_id = items[0]["id"]
    item.priority = 20
    repo.upsert_memory_item(item)
    assert repo.get_memory_items("b1", status="active")[0]["priority"] == 20
    assert repo.get_memory_items("b1", status="cold") == []

    vid = repo.create_analysis_version(
        "b1", "v1", model_name="deepseek-chat", prompt_version="speaker-v1.0", analyzer_version="0.1"
    )
    versions = repo.get_analysis_versions("b1")
    assert versions[0]["id"] == vid
    assert versions[0]["model_name"] == "deepseek-chat"


def test_delete_book_cascades_v2_rows(repo, store, test_novel):
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    repo.sync_book_structure("n1", _parse_book(test_novel))
    cid = repo.get_or_create_character("n1", "张三")
    repo.add_alias(cid, "张师兄")
    state = NarrativeState(current_chapter=0, recent_summary="x")
    repo.save_narrative_state("n1", "c0", state)
    repo.save_analysis_result("n1", "c0", AnalysisResult(chunk_id="c0"))
    repo.start_stage("n1", "c0", "analyze")
    repo.upsert_memory_item(MemoryItem(book_id="n1", content="m"))

    assert len(repo.get_segments("n1")) > 0
    store.delete_book("n1")

    assert repo.get_chapters("n1") == []
    assert repo.get_segments("n1") == []
    assert repo.get_scenes("n1") == []
    assert repo.list_characters("n1") == []
    assert repo.list_aliases("n1") == []
    assert repo.get_latest_narrative_state("n1") is None
    assert repo.get_analysis_result("n1", "c0") is None
    assert repo.get_memory_items("n1") == []
    assert store.get_books() == []


def test_v1_api_regression_after_migration(store):
    """迁移后 V1 API 行为不变。"""
    store.add_book("b1", "书", "/tmp/b.txt")
    profiles = [
        type(
            "P",
            (),
            {
                "name": "李耀",
                "gender": "男",
                "age_group": "青年",
                "personality": ["坚毅"],
                "role_type": "主角",
                "speaking_style": "沉稳",
                "summary": "修真者",
                "voice_id": "v1",
            },
        )()
    ]
    store.save_characters("b1", profiles)
    assert store.get_characters("b1")[0]["name"] == "李耀"
    store.update_character_voice("b1", "李耀", "voice-x", "edge-tts", {"rate": 1.0})
    vm = store.get_voice_map("b1")
    assert vm["李耀"]["voice_id"] == "voice-x"
    assert vm["李耀"]["voice_params"] == {"rate": 1.0}
    assert vm["_narrator_"]["voice_id"] == "zh-CN-XiaoxiaoNeural"


def test_save_voice_map_backfills_character_id(store):
    """S3 回归：save_voice_map 不再把 voice_map.character_id 清成 NULL。"""
    store.add_book("b1", "书", "/tmp/b.txt")
    profile = type(
        "P",
        (),
        {
            "name": "李耀",
            "gender": "男",
            "age_group": "青年",
            "personality": ["坚毅"],
            "role_type": "主角",
            "speaking_style": "",
            "summary": "",
            "voice_id": "v1",
        },
    )()
    cid = store.upsert_character_profile("b1", profile)
    assert cid is not None

    # 模拟 _on_analysis_finished 的全量保存流程
    store.save_voice_map(
        "b1",
        {"李耀": {"voice_id": "voice-x", "driver": "edge-tts", "voice_params": None}},
    )
    conn = store._connect()
    row = conn.execute(
        "SELECT character_id FROM voice_map WHERE book_id = ? AND speaker_name = ?",
        ("b1", "李耀"),
    ).fetchone()
    assert row is not None
    assert row["character_id"] == cid, "save_voice_map 应回填 character_id"


def test_update_character_voice_matches_canonical_name(store):
    """S3 补充：update_character_voice 按 canonical_name 也能命中角色。"""
    store.add_book("b1", "书", "/tmp/b.txt")
    profile = type(
        "P",
        (),
        {
            "name": "李耀",
            "gender": "男",
            "age_group": "青年",
            "personality": [],
            "role_type": "主角",
            "speaking_style": "",
            "summary": "",
            "voice_id": "",
        },
    )()
    cid = store.upsert_character_profile("b1", profile)
    # 模拟 canonical 提升：name 变为旧称呼、canonical_name 仍是正式名
    conn = store._connect()
    conn.execute(
        "UPDATE characters SET name = '少年', canonical_name = '李耀' WHERE id = ?",
        (cid,),
    )
    conn.commit()

    store.update_character_voice("b1", "李耀", "voice-y", "edge-tts", {"rate": 0.9})
    vm = store.get_voice_map("b1")
    assert vm["李耀"]["voice_id"] == "voice-y"
    row = conn.execute(
        "SELECT character_id FROM voice_map WHERE book_id = ? AND speaker_name = ?",
        ("b1", "李耀"),
    ).fetchone()
    assert row["character_id"] == cid
