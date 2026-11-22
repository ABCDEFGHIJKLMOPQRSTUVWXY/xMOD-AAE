# -*- coding: utf-8 -*-
"""P2-06：完整指纹复用、重分析范围上限、partial/stale 语义。

硬约束：
- 复用必须由完整输入指纹证明（文本/人工修订/修订/计划/计划指纹）；
- 相距很远的多个直接目标一个都不能漏；
- 传播达到上限时：旧结果保留可读，但标 stale，且任务报 partial；
- stale 来源不再进入检索上下文；重新发布后标记自动清除。
"""
from __future__ import annotations

import pytest

from analysis_pipeline import reuse
from analysis_pipeline.models import AnalysisChunk, MemoryItem
from analysis_pipeline.retrieval import RetrievalScope, ScopedRetrieval
from character_engine.character_store import CharacterStore
from services.analysis_service import plan_reanalysis
from storage import identity
from storage.repository import AnalysisRepository


def _chunk(seq: int) -> AnalysisChunk:
    return AnalysisChunk(
        chunk_id=f"b:c{seq}",
        book_id="b",
        chapter_id=1,
        chapter_index=seq // 10,
        sequence=seq,
        text=f"正文{seq}",
        global_start=seq * 10,
        global_end=seq * 10 + 4,
    )


def _chunks(count: int) -> list[AnalysisChunk]:
    return [_chunk(i) for i in range(count)]


# ── 范围规划（纯函数）────────────────────────────────────────────


def test_no_targets_means_no_work():
    targets, stale, truncated = plan_reanalysis(_chunks(10), set())
    assert targets == set()
    assert stale == []
    assert truncated is False


def test_distant_direct_targets_are_never_dropped():
    chunks = _chunks(60)
    targets, stale, truncated = plan_reanalysis(
        chunks, {"b:c5", "b:c50"}, propagation_cap=10
    )
    assert "b:c5" in targets, "直接命中必须重跑"
    assert "b:c50" in targets, "远处目标不能被传播上限丢掉"
    assert truncated is True
    assert "b:c50" not in stale, "直接命中块不能被标 stale"
    assert stale, "被截断的中间块要标 stale"
    assert all(chunk_id not in targets for chunk_id in stale)


def test_without_cap_everything_after_earliest_is_covered():
    chunks = _chunks(30)
    targets, stale, truncated = plan_reanalysis(chunks, {"b:c3"}, propagation_cap=0)
    assert len(targets) == 27
    assert stale == []
    assert truncated is False


def test_cap_counts_from_earliest_hit():
    chunks = _chunks(20)
    targets, stale, _ = plan_reanalysis(chunks, {"b:c8"}, propagation_cap=5)
    assert {"b:c8", "b:c9", "b:c10", "b:c11", "b:c12"} <= targets
    assert "b:c13" not in targets
    assert "b:c13" in stale


# ── 完整指纹 ───────────────────────────────────────────────────


def test_fingerprint_covers_text_manual_plan_and_identity():
    base = dict(
        chunk_id="b:c0",
        text="正文",
        manual_revision=1,
        revision_id="rev-a",
        chunk_plan_id="plan-a",
        plan_fingerprint="planhash",
    )
    fingerprint = reuse.input_fingerprint(**base)
    assert fingerprint == reuse.input_fingerprint(**base)
    for override in (
        {"text": "改了"},
        {"manual_revision": 2},
        {"revision_id": "rev-b"},
        {"chunk_plan_id": "plan-b"},
        {"plan_fingerprint": "other"},
    ):
        assert reuse.input_fingerprint(**{**base, **override}) != fingerprint


def test_legacy_attempt_fingerprint_does_not_match():
    """旧 attempt 存的是 v1 指纹（无修订/计划），不能与 v2 相等。"""
    legacy = reuse.input_fingerprint(
        chunk_id="b:c0",
        text="正文",
        manual_revision=0,
        revision_id="",
        chunk_plan_id="",
        plan_fingerprint="",
    )
    current = reuse.input_fingerprint(
        chunk_id="b:c0",
        text="正文",
        manual_revision=0,
        revision_id="legacy:b:x",
        chunk_plan_id="plan:b:y",
        plan_fingerprint="planner-v1-hash",
    )
    assert legacy != current


# ── 数据库侧 ────────────────────────────────────────────────────


@pytest.fixture()
def repo_env(tmp_path):
    db = str(tmp_path / "policy.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b", "书", "/tmp/missing.txt")
    with repo.transaction():
        identity.register_legacy_identity(repo._connect(), "b")
    yield repo
    repo.close()
    store.close()


def _ident(repo) -> dict:
    return repo.get_book_identity("b")


def _publish(repo, chunk_id: str, verdict: str = "ok", fingerprint: str = "") -> int:
    ident = _ident(repo)
    attempt_id = repo.create_attempt(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        chunk_id,
        verdict=verdict,
        input_fingerprint=fingerprint,
    )
    repo.publish_effective(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        chunk_id,
        attempt_id,
    )
    return attempt_id


def test_reusable_attempt_requires_matching_fingerprint(repo_env):
    repo = repo_env
    ident = _ident(repo)
    _publish(repo, "b:c0", fingerprint="fp-1")

    hit = reuse.reusable_attempt(
        repo,
        book_id="b",
        revision_id=ident["current_revision_id"],
        chunk_plan_id=ident["current_chunk_plan_id"],
        chunk_id="b:c0",
        fingerprint="fp-1",
    )
    assert hit is not None
    assert (
        reuse.reusable_attempt(
            repo,
            book_id="b",
            revision_id=ident["current_revision_id"],
            chunk_plan_id=ident["current_chunk_plan_id"],
            chunk_id="b:c0",
            fingerprint="fp-2",
        )
        is None
    )


def test_failed_attempt_is_never_reused(repo_env):
    repo = repo_env
    ident = _ident(repo)
    attempt_id = repo.create_attempt(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        "b:c0",
        verdict="failed",
        input_fingerprint="fp-1",
    )
    # 发布层拒绝让失败尝试成为有效结果（P1-06 的硬约束）
    with pytest.raises(ValueError):
        repo.publish_effective(
            "b",
            ident["current_revision_id"],
            ident["current_chunk_plan_id"],
            "b:c0",
            attempt_id,
        )
    # 没有有效结果 → 不可复用
    assert (
        reuse.reusable_attempt(
            repo,
            book_id="b",
            revision_id=ident["current_revision_id"],
            chunk_plan_id=ident["current_chunk_plan_id"],
            chunk_id="b:c0",
            fingerprint="fp-1",
        )
        is None
    )


def test_stale_mark_blocks_reuse_and_can_be_cleared(repo_env):
    repo = repo_env
    ident = _ident(repo)
    _publish(repo, "b:c0", fingerprint="fp-1")
    marked = repo.mark_stale_chunks(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        ["b:c0"],
        "propagation_limit",
    )
    assert marked == 1
    assert len(repo.list_stale_chunks("b", ident["current_revision_id"], ident["current_chunk_plan_id"])) == 1
    assert (
        reuse.reusable_attempt(
            repo,
            book_id="b",
            revision_id=ident["current_revision_id"],
            chunk_plan_id=ident["current_chunk_plan_id"],
            chunk_id="b:c0",
            fingerprint="fp-1",
        )
        is None
    ), "标了 stale 的块不能再按旧指纹复用"

    from storage import revisions

    with repo.transaction():
        revisions.clear_stale_chunk(
            repo._connect(),
            "b",
            ident["current_revision_id"],
            ident["current_chunk_plan_id"],
            "b:c0",
        )
    assert repo.list_stale_chunks("b", ident["current_revision_id"], ident["current_chunk_plan_id"]) == []
    assert (
        reuse.reusable_attempt(
            repo,
            book_id="b",
            revision_id=ident["current_revision_id"],
            chunk_plan_id=ident["current_chunk_plan_id"],
            chunk_id="b:c0",
            fingerprint="fp-1",
        )
        is not None
    )


def test_stale_sources_are_excluded_from_retrieval(repo_env):
    repo = repo_env
    ident = _ident(repo)
    attempt_id = _publish(repo, "b:c0")
    repo.upsert_memory_item(
        MemoryItem(
            book_id="b",
            item_type="fact",
            content="被截断块里的事实",
            priority=5,
            source_chapter=0,
            source_chunk_sequence=0,
            source_chunk_id="b:c0",
            source_revision_id=ident["current_revision_id"],
            source_chunk_plan_id=ident["current_chunk_plan_id"],
            source_attempt_id=attempt_id,
        )
    )
    scope = RetrievalScope(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        0,
        5,
    )
    retrieval = ScopedRetrieval(repo)
    assert [row["content"] for row in retrieval.memory_items(scope)] == ["被截断块里的事实"]

    repo.mark_stale_chunks(
        "b",
        ident["current_revision_id"],
        ident["current_chunk_plan_id"],
        ["b:c0"],
        "propagation_limit",
    )
    assert retrieval.memory_items(scope) == [], "stale 来源不能进入上下文"
