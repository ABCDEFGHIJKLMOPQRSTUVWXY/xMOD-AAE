# -*- coding: utf-8 -*-
"""P1-01：连接作用域、显式事务与错误传播。

三条不变式：

1. 连接按线程分配，CharacterStore 与 AnalysisRepository 在同一线程共用一条；
2. 显式 transaction() 覆盖其内部所有写入——任一步骤抛异常，整体回滚；
3. 查询/写入失败向上抛，不再「打印一行然后返回空列表」。
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from analysis_pipeline.models import AnalysisResult
from character_engine.character_store import CharacterStore
from storage.connection import BUSY_TIMEOUT_MS
from storage.errors import RepositoryQueryError, RepositoryWriteError
from storage.repository import AnalysisRepository


@pytest.fixture()
def db(tmp_path):
    path = str(tmp_path / "store.db")
    store = CharacterStore(path)
    store.init_db()
    repo = AnalysisRepository(path)
    yield path, store, repo
    store.close()
    repo.close()


def _count(path: str, table: str) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def _steps(store, repo, book_id: str = "b2"):
    return [
        lambda: store.add_book(book_id, "书二", "/tmp/b2.txt"),
        lambda: repo.get_or_create_character(book_id, "甲"),
        lambda: repo.save_analysis_result(
            book_id,
            "ch0",
            AnalysisResult(chunk_id="ch0"),
            status="ok",
            confidence=0.5,
        ),
    ]


def test_connection_pragmas_and_sharing(db):
    _path, store, repo = db
    conn = repo._connect()

    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == BUSY_TIMEOUT_MS
    assert conn.isolation_level is None, "自动提交模式：事务边界只能由 transaction() 控制"
    assert conn is store._connect(), "同一库同一线程必须共用一条连接"


def test_connections_are_per_thread(db):
    _path, store, repo = db
    main_conn = repo._connect()
    captured: dict = {}

    def worker():
        captured["conn"] = repo._connect()
        store.add_book("thread-book", "线程书", "/tmp/t.txt")

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert captured["conn"] is not main_conn
    assert repo._db.thread_connection_count() == 2
    assert store.get_book("thread-book") is not None, "子线程提交的数据主线程应可见"


def test_legacy_write_commits_without_transaction(db):
    path, store, _repo = db
    store.add_book("b1", "书一", "/tmp/b1.txt")
    assert _count(path, "books") == 1


def test_transaction_commits_all_steps(db):
    path, store, repo = db
    with repo.transaction():
        for step in _steps(store, repo):
            step()

    assert not repo.in_transaction()
    assert _count(path, "books") == 1
    assert _count(path, "characters") == 1
    assert _count(path, "analysis_results") == 1


@pytest.mark.parametrize("fail_index", [0, 1, 2])
def test_transaction_rolls_back_at_each_write_step(db, fail_index):
    path, store, repo = db
    tables = ("books", "characters", "analysis_results")
    before = {table: _count(path, table) for table in tables}

    with pytest.raises(RuntimeError, match="injected"):
        with repo.transaction():
            for index, step in enumerate(_steps(store, repo)):
                step()
                if index == fail_index:
                    raise RuntimeError("injected")

    after = {table: _count(path, table) for table in tables}
    assert after == before, f"第 {fail_index} 步失败后仍有部分写入落库"
    assert not repo.in_transaction()


def test_nested_transaction_rolls_back_inner_only(db):
    path, store, repo = db
    with repo.transaction():
        store.add_book("outer", "外层", "/tmp/o.txt")
        with pytest.raises(RuntimeError):
            with repo.transaction():
                repo.get_or_create_character("outer", "内层")
                raise RuntimeError("inner")

    assert _count(path, "books") == 1, "外层事务应当保住自己的写入"
    assert _count(path, "characters") == 0, "内层事务应当独立回滚"


def test_query_failure_raises_instead_of_empty_list(tmp_path):
    repo = AnalysisRepository(str(tmp_path / "empty.db"))
    store = CharacterStore(str(tmp_path / "empty2.db"))
    try:
        with pytest.raises(RepositoryQueryError):
            repo.list_characters("any-book")
        with pytest.raises(RepositoryQueryError):
            store.get_characters("any-book")
    finally:
        repo.close()
        store.close()


def test_write_failure_raises_and_leaves_no_row(db):
    path, _store, repo = db
    before = _count(path, "relationships")
    with pytest.raises(RepositoryWriteError):
        repo.save_relationship("no-such-book", 1, 2, "同门", "active", 0.5, None)
    assert _count(path, "relationships") == before
    assert not repo.in_transaction(), "写失败不能把事务留在打开状态"
