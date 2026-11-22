# -*- coding: utf-8 -*-
"""P1-04：人工覆盖独立保存、可清除、带修订号。"""
from __future__ import annotations

import pytest

from character_engine.character_store import CharacterStore
from services.analysis_service import parse_book_text
from services.manual_overrides import ManualOverrideError, ManualOverrideService
from storage.repository import AnalysisRepository

TEXT = "第一章 小村\n\n李耀走进院子。\n“师兄，今天练什么？”\n"


@pytest.fixture()
def env(tmp_path):
    from tests.fixtures.test_novel_a import FULL_TEXT

    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    store.add_book("b1", "测试书", str(tmp_path / "novel.txt"))
    repo.sync_book_structure("b1", parse_book_text(TEXT))

    # 第一个对白段作为人工覆盖目标
    chapter = repo.get_chapters("b1")[0]
    dialogue = next(
        s
        for s in repo.get_segments_by_chapter(chapter["id"])
        if s["type"] == "dialogue"
    )
    segment_id = f"ch{chapter['chapter_index']}:p{dialogue['para_index']}:s{dialogue['span_index']}"
    li_yao = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    yield db_path, repo, store, segment_id, li_yao
    repo.close()
    store.close()


def test_set_speaker_writes_override_and_bumps_revision(env):
    _db, repo, _store, segment_id, character_id = env
    service = ManualOverrideService(repo)
    before = repo.get_manual_revision("b1")

    result = service.set_speaker("b1", segment_id, character_id)

    assert result["revision"] == before + 1
    assert repo.get_manual_revision("b1") == before + 1
    row = repo.resolve_segment("b1", segment_id)
    assert row["speaker_id"] == character_id
    assert row["speaker_source"] == "manual"
    override = service.get_speaker_override("b1", segment_id)
    assert override is not None
    assert override["revision"] == before + 1
    assert '"character_id"' in override["value_json"]


def test_clear_speaker_restores_previous_value(env):
    _db, repo, _store, segment_id, character_id = env
    service = ManualOverrideService(repo)
    original = repo.resolve_segment("b1", segment_id)

    service.set_speaker("b1", segment_id, character_id)
    cleared = service.clear_speaker("b1", segment_id)

    restored = repo.resolve_segment("b1", segment_id)
    assert cleared["had_override"] is True
    assert restored["speaker_id"] == original["speaker_id"]
    assert restored["speaker_source"] == (original["speaker_source"] or "")
    assert service.get_speaker_override("b1", segment_id) is None
    assert repo.get_manual_revision("b1") == 2, "设置与清除各自递增一次"


def test_cross_book_character_is_rejected(env, tmp_path):
    _db, repo, store, segment_id, _character_id = env
    store.add_book("b2", "别的书", str(tmp_path / "other.txt"))
    other_character = repo.get_or_create_character("b2", "丁铃铛", canonical_name="丁铃铛")
    service = ManualOverrideService(repo)
    before = repo.get_manual_revision("b1")

    with pytest.raises(ManualOverrideError):
        service.set_speaker("b1", segment_id, other_character)

    assert repo.get_manual_revision("b1") == before, "被拒绝的请求不能留下修订号"
    assert service.get_speaker_override("b1", segment_id) is None
    assert repo.resolve_segment("b1", segment_id)["speaker_source"] != "manual"


def test_input_fingerprint_changes_with_manual_edits(env):
    _db, repo, _store, segment_id, character_id = env
    service = ManualOverrideService(repo)
    baseline = service.input_fingerprint("b1")

    service.set_speaker("b1", segment_id, character_id)
    after_set = service.input_fingerprint("b1")
    service.clear_speaker("b1", segment_id)
    after_clear = service.input_fingerprint("b1")

    assert baseline != after_set, "人工一改，在途分析的输入指纹就必须变化"
    assert after_set != after_clear, "清除也是一次人工变更，必须让在途结果过期"
    assert repo.get_manual_revision("b1") == 2, "指纹包含修订号，反映的是历史而不是快照"


def test_legacy_manual_attributions_are_migrated(tmp_path):
    import storage.migrations as migrations
    from unittest import mock

    db_path = str(tmp_path / "v4.db")
    with mock.patch.object(migrations, "_migrate_v5", lambda conn: 4), mock.patch.object(
        migrations, "_migrate_v6", lambda conn: 5
    ), mock.patch.object(migrations, "_migrate_v7", lambda conn: 6):
        store = CharacterStore(db_path)
        store.init_db()
    repo = AnalysisRepository(db_path)
    conn = repo._connect()

    conn.execute("INSERT INTO books(id, title, filepath) VALUES ('legacy', '旧书', '')")
    conn.execute(
        "INSERT INTO chapters(book_id, chapter_index, title) VALUES ('legacy', 0, '第一章')"
    )
    chapter_id = conn.execute("SELECT id FROM chapters").fetchone()[0]
    conn.execute(
        "INSERT INTO segments(chapter_id, segment_index, type, text, para_index, span_index,"
        " speaker_source) VALUES (?, 0, 'dialogue', '旧的人工归属', 0, 1, 'manual')",
        (chapter_id,),
    )
    conn.commit()

    assert migrations.migrate(conn) == migrations.CURRENT_VERSION
    rows = conn.execute(
        "SELECT target_id, source, revision FROM manual_overrides"
    ).fetchall()
    assert [tuple(row) for row in rows] == [("ch0:p0:s1", "legacy", 1)]
    assert conn.execute(
        "SELECT manual_revision FROM books WHERE id = 'legacy'"
    ).fetchone()[0] == 1
    conn.close()
    repo.close()
    store.close()
