# -*- coding: utf-8 -*-
"""P2-05：按书/修订/计划/进度约束的检索——泄漏样本。

硬门槛（计划 §5 P2-05 完成条件）：
- A 书不读取 B 书；
- 前章不读取后章的别名、角色显示名、关系；
- 失效来源（换计划、重新发布、失败未发布、无来源的旧知识）不进上下文。
"""
from __future__ import annotations

import pytest

from analysis_pipeline.models import MemoryItem
from analysis_pipeline.retrieval import RetrievalScope, ScopeError, ScopedRetrieval
from character_engine.character_store import CharacterStore
from storage import identity
from storage.repository import AnalysisRepository


@pytest.fixture()
def env(tmp_path):
    db = str(tmp_path / "scope.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    for book_id in ("book-a", "book-b"):
        store.add_book(book_id, book_id, "/tmp/missing.txt")
        with repo.transaction():
            identity.register_legacy_identity(repo._connect(), book_id)
    yield repo
    repo.close()
    store.close()


def _ident(repo, book_id: str) -> dict:
    return repo.get_book_identity(book_id)


def _scope(repo, book_id: str = "book-a", chapter: int = 0, seq: int = 0, plan: str = "") -> RetrievalScope:
    ident = _ident(repo, book_id)
    return RetrievalScope(
        book_id,
        ident["current_revision_id"],
        plan or ident["current_chunk_plan_id"],
        chapter,
        seq,
    )


def _attempt(repo, book_id: str = "book-a", seq: int = 0, plan: str = "") -> int:
    ident = _ident(repo, book_id)
    chunk_id = f"{book_id}:c{seq}"
    attempt_id = repo.create_attempt(
        book_id,
        ident["current_revision_id"],
        plan or ident["current_chunk_plan_id"],
        chunk_id,
        verdict="ok",
    )
    repo.publish_effective(
        book_id,
        ident["current_revision_id"],
        plan or ident["current_chunk_plan_id"],
        chunk_id,
        attempt_id,
    )
    return attempt_id


def _fact(repo, content: str, book_id: str = "book-a", seq: int = 0, chapter: int = 0, plan: str = "") -> None:
    attempt_id = _attempt(repo, book_id, seq, plan)
    ident = _ident(repo, book_id)
    repo.upsert_memory_item(
        MemoryItem(
            book_id=book_id,
            item_type="fact",
            content=content,
            priority=5,
            source_chapter=chapter,
            source_chunk_sequence=seq,
            source_chunk_id=f"{book_id}:c{seq}",
            source_revision_id=ident["current_revision_id"],
            source_chunk_plan_id=plan or ident["current_chunk_plan_id"],
            source_attempt_id=attempt_id,
        )
    )


def _character(repo, name: str, book_id: str = "book-a", chapter: int = 0, aliases=()) -> int:
    cid = repo.get_or_create_character(
        book_id, name, canonical_name=name, first_seen_chapter=chapter
    )
    for alias in aliases:
        repo.add_alias(cid, alias, "nickname", 0.9, "llm", first_seen_chapter=chapter)
    return cid


def _relationship(repo, a: int, b: int, book_id: str = "book-a", chapter: int = 0, seq: int = 0) -> None:
    attempt_id = _attempt(repo, book_id, seq)
    ident = _ident(repo, book_id)
    repo.save_relationship(
        book_id=book_id,
        character_a=a,
        character_b=b,
        relationship_type="师徒",
        status="",
        confidence=0.9,
        source_segment_id=None,
        first_seen_chapter=chapter,
        source_revision_id=ident["current_revision_id"],
        source_chunk_plan_id=ident["current_chunk_plan_id"],
        source_attempt_id=attempt_id,
    )


def test_books_never_see_each_other(env):
    repo = env
    a_id = _character(repo, "甲书角色", "book-a")
    b_id = _character(repo, "乙书角色", "book-b")
    _fact(repo, "甲书事实", "book-a")
    _fact(repo, "乙书事实", "book-b")

    retrieval = ScopedRetrieval(repo)
    scope_a = _scope(repo, "book-a")
    assert [row["id"] for row in retrieval.characters(scope_a)] == [a_id]
    assert [row["content"] for row in retrieval.memory_items(scope_a)] == ["甲书事实"]

    with pytest.raises(ScopeError):
        retrieval.characters(RetrievalScope("", "r", "p", 0, 0))
    # 换修订/换计划后，记忆来源对不上 → 不注入（角色是全书身份，不受修订约束）
    assert (
        retrieval.memory_items(
            RetrievalScope("book-a", "other-revision", "other-plan", 0, 99)
        )
        == []
    )


def test_future_chapter_characters_and_aliases_are_hidden(env):
    repo = env
    early = _character(repo, "早出现", chapter=0)
    late = _character(repo, "后出现", chapter=3, aliases=("后章外号",))
    retrieval = ScopedRetrieval(repo)

    early_scope = _scope(repo, "book-a", chapter=1)
    ids = [row["id"] for row in retrieval.characters(early_scope)]
    assert early in ids
    assert late not in ids, "后章角色不能在前章上下文出现"

    aliases = retrieval.aliases(early_scope)
    assert "后章外号" not in {alias for values in aliases.values() for alias in values}

    later_scope = _scope(repo, "book-a", chapter=3)
    ids_later = [row["id"] for row in retrieval.characters(later_scope)]
    assert late in ids_later
    assert "后章外号" in retrieval.aliases(later_scope)[late]


def test_future_relationship_is_hidden(env):
    repo = env
    a = _character(repo, "甲", chapter=0)
    b = _character(repo, "乙", chapter=0)
    _relationship(repo, a, b, chapter=2)
    retrieval = ScopedRetrieval(repo)

    assert retrieval.relationships(_scope(repo, "book-a", chapter=1)) == []
    assert len(retrieval.relationships(_scope(repo, "book-a", chapter=2))) == 1


def test_future_fact_is_hidden(env):
    repo = env
    _fact(repo, "第 10 块才知道的事", seq=10)
    retrieval = ScopedRetrieval(repo)
    assert retrieval.memory_items(_scope(repo, "book-a", seq=9)) == []
    assert [row["content"] for row in retrieval.memory_items(_scope(repo, "book-a", seq=10))] == [
        "第 10 块才知道的事"
    ]


def test_stale_source_after_republish_is_hidden(env):
    repo = env
    _fact(repo, "第一版事实", seq=0)
    stale_attempt = repo.get_effective_result(
        "book-a",
        _ident(repo, "book-a")["current_revision_id"],
        _ident(repo, "book-a")["current_chunk_plan_id"],
        "book-a:c0",
    )["attempt_id"]

    # 同一块重新发布 → 有效指针换人，旧来源失效（不删数据，只是不再注入）
    _attempt(repo, "book-a", seq=0)
    retrieval = ScopedRetrieval(repo)
    assert retrieval.memory_items(_scope(repo, "book-a", seq=1)) == [], "旧来源必须失效"
    assert repo.get_effective_result(
        "book-a",
        _ident(repo, "book-a")["current_revision_id"],
        _ident(repo, "book-a")["current_chunk_plan_id"],
        "book-a:c0",
    )["attempt_id"] != stale_attempt


def test_other_plan_sources_are_hidden(env):
    repo = env
    ident = _ident(repo, "book-a")
    from storage import revisions

    with repo.transaction():
        other_plan = revisions.ensure_chunk_plan(
            repo._connect(), "book-a", ident["current_revision_id"], {"model": "other"}
        )["chunk_plan_id"]
    _fact(repo, "旧计划的事实", seq=0, plan=other_plan)

    retrieval = ScopedRetrieval(repo)
    assert retrieval.memory_items(_scope(repo, "book-a", seq=1)) == [], (
        "重叠旧计划的事实不能进入当前计划上下文"
    )


def test_unprovenanced_legacy_knowledge_is_hidden(env):
    repo = env
    repo.upsert_memory_item(
        MemoryItem(book_id="book-a", item_type="fact", content="来源不明的旧事实", priority=9)
    )
    retrieval = ScopedRetrieval(repo)
    assert retrieval.memory_items(_scope(repo, "book-a", seq=99)) == []
