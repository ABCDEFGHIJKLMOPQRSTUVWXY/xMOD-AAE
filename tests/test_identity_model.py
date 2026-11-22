# -*- coding: utf-8 -*-
"""P1-02：legacy 修订、冻结切块计划、attempt 与有效结果指针。"""
from __future__ import annotations

import sqlite3
from unittest import mock

import pytest

from storage.errors import RepositoryWriteError
from storage.migrations import CURRENT_VERSION


@pytest.fixture()
def env(tmp_path):
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    db_path = str(tmp_path / "store.db")
    ctx = seed_analyzed_store(db_path, str(tmp_path))
    yield db_path, BOOK_ID, ctx
    ctx["repo"].close()
    ctx["store"].close()


def test_identity_is_registered_and_deterministic(env):
    db_path, book_id, ctx = env
    repo = ctx["repo"]

    identity = repo.get_book_identity(book_id)
    assert identity["current_revision_id"].startswith("legacy:")
    assert identity["current_chunk_plan_id"].startswith("plan:")

    again = repo.ensure_book_identity(book_id)
    assert again["revision_id"] == identity["current_revision_id"]
    assert again["chunk_plan_id"] == identity["current_chunk_plan_id"]

    revisions = repo._rows(
        "SELECT * FROM text_revisions WHERE book_id = ?", (book_id,)
    )
    assert len(revisions) == 1, "同一份结构重复登记不能产生第二条修订"
    plans = repo._rows("SELECT * FROM chunk_plans WHERE book_id = ?", (book_id,))
    assert len(plans) == 1


def test_revision_records_parser_and_hashes(env):
    db_path, book_id, ctx = env
    repo = ctx["repo"]
    identity = repo.get_book_identity(book_id)
    revision = repo.get_revision(identity["current_revision_id"])

    assert revision["revision_kind"] == "legacy"
    assert revision["parser_version"], "必须记录解析器版本"
    assert revision["normalized_hash"], "已解析文本的指纹必须可算"
    assert revision["source_hash"] is not None, "种子小说的原文件存在，应当取到源哈希"
    assert revision["source_hash_verified"] == 1
    assert revision["char_count"] > 0

    plan = repo.get_chunk_plan(identity["current_chunk_plan_id"])
    assert plan["revision_id"] == revision["revision_id"]
    assert plan["planner_version"] and plan["config_hash"]


def test_missing_source_file_is_marked_unverified(tmp_path):
    from character_engine.character_store import CharacterStore
    from storage.repository import AnalysisRepository

    db_path = str(tmp_path / "nofile.db")
    store = CharacterStore(db_path)
    store.init_db()
    store.add_book("no-file-book", "没有原文件", str(tmp_path / "missing.txt"))
    repo = AnalysisRepository(db_path)
    try:
        identity = repo.ensure_book_identity("no-file-book")
        revision = repo.get_revision(identity["revision_id"])
        assert revision["source_hash"] is None, "取不到原文件就不能伪造哈希"
        assert revision["source_hash_verified"] == 0
    finally:
        store.close()
        repo.close()


def test_attempt_history_and_effective_pointer(env):
    _db, book_id, ctx = env
    repo = ctx["repo"]
    identity = repo.get_book_identity(book_id)
    revision_id = identity["current_revision_id"]
    plan_id = identity["current_chunk_plan_id"]

    failed = repo.create_attempt(
        book_id, revision_id, plan_id, "ch-0", "failed", error_code="provider_timeout"
    )
    ok = repo.create_attempt(
        book_id, revision_id, plan_id, "ch-0", "ok", candidate_json='{"summary": "ok"}'
    )
    assert repo.get_attempt(ok)["attempt_no"] == 2, "同一块的新尝试必须追加"

    repo.publish_effective(book_id, revision_id, plan_id, "ch-0", ok)
    effective = repo.get_effective_result(book_id, revision_id, plan_id, "ch-0")
    assert effective["attempt_id"] == ok
    assert effective["verdict"] == "ok"

    with pytest.raises(ValueError):
        repo.publish_effective(book_id, revision_id, plan_id, "ch-0", failed)
    assert (
        repo.get_effective_result(book_id, revision_id, plan_id, "ch-0")["attempt_id"]
        == ok
    ), "失败的尝试不能顶掉已有有效结果"


def test_publish_rejects_attempt_from_another_book(env, tmp_path):
    _db, book_id, ctx = env
    repo = ctx["repo"]
    store = ctx["store"]
    identity = repo.get_book_identity(book_id)

    store.add_book("other-book", "别的书", str(tmp_path / "other.txt"))
    other = repo.ensure_book_identity("other-book")
    attempt = repo.create_attempt(
        book_id,
        identity["current_revision_id"],
        identity["current_chunk_plan_id"],
        "ch-0",
        "ok",
    )

    with pytest.raises(ValueError):
        repo.publish_effective(
            "other-book",
            other["revision_id"],
            other["chunk_plan_id"],
            "ch-0",
            attempt,
        )


def test_v4_backfills_existing_results_and_is_idempotent(tmp_path):
    import storage.migrations as migrations
    from character_engine.character_store import CharacterStore
    from storage.repository import AnalysisRepository

    db_path = str(tmp_path / "v3.db")
    with mock.patch.object(migrations, "_migrate_v4", lambda conn: 3), mock.patch.object(
        migrations, "_migrate_v5", lambda conn: 4
    ), mock.patch.object(migrations, "_migrate_v6", lambda conn: 5), mock.patch.object(
        migrations, "_migrate_v7", lambda conn: 6
    ):
        store = CharacterStore(db_path)
        store.init_db()

    conn = store._connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3

    conn.execute(
        "INSERT INTO books(id, title, filepath) VALUES ('legacy-book', '旧书', '')"
    )
    conn.execute(
        "INSERT INTO chapters(book_id, chapter_index, title) "
        "VALUES ('legacy-book', 0, '第一章')"
    )
    chapter_id = conn.execute("SELECT id FROM chapters").fetchone()[0]
    conn.execute(
        "INSERT INTO segments(chapter_id, segment_index, type, text, para_index, span_index) "
        "VALUES (?, 0, 'narration', '正文', 0, -1)",
        (chapter_id,),
    )
    conn.execute(
        "INSERT INTO analysis_results(book_id, chunk_id, result_json, status) "
        "VALUES ('legacy-book', 'ch0', '{\"a\": 1}', 'ok')"
    )
    conn.execute(
        "INSERT INTO analysis_results(book_id, chunk_id, result_json, status) "
        "VALUES ('legacy-book', 'ch1', '{}', 'failed')"
    )

    assert migrations.migrate(conn) == CURRENT_VERSION
    identity = conn.execute(
        "SELECT current_revision_id, current_chunk_plan_id FROM books "
        "WHERE id = 'legacy-book'"
    ).fetchone()
    assert identity[0] and identity[1]

    attempts = conn.execute(
        "SELECT chunk_id, verdict FROM analysis_attempts ORDER BY chunk_id"
    ).fetchall()
    assert [tuple(row) for row in attempts] == [("ch0", "ok"), ("ch1", "failed")]
    effective = conn.execute(
        "SELECT chunk_id FROM effective_chunk_results ORDER BY chunk_id"
    ).fetchall()
    assert [row[0] for row in effective] == ["ch0"], "只有 ok/low_confidence 能成为有效结果"

    # 强制回退版本号重跑：ID 与行数都不变
    conn.execute("PRAGMA user_version = 3")
    assert migrations.migrate(conn) == CURRENT_VERSION
    same_identity = conn.execute(
        "SELECT current_revision_id, current_chunk_plan_id FROM books "
        "WHERE id = 'legacy-book'"
    ).fetchone()
    assert tuple(same_identity) == tuple(identity)
    assert conn.execute("SELECT COUNT(*) FROM analysis_attempts").fetchone()[0] == 2
    conn.close()
    store.close()
    AnalysisRepository(db_path).close()
