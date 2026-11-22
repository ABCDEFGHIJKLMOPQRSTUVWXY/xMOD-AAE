# -*- coding: utf-8 -*-
"""M8 验收：Memory Compression / Retrieval（Active/Cold 分层、case7 唤醒、
预算约束、cold 数据不丢）。

P2-05 起检索必须带 RetrievalScope，且只有「位置不超前 + 来源仍有效」的知识会
被注入。本文件用 _fact/_relationship 帮助函数按发布路径的真实形状写来源。
"""
import pytest

from analysis_pipeline.memory_manager import MemoryManager
from analysis_pipeline.models import (
    ActiveCharacter,
    AnalysisChunk,
    MemoryItem,
    NarrativeState,
)
from analysis_pipeline.retrieval import RetrievalScope, ScopeError
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository

BOOK = "b1"


@pytest.fixture
def env(tmp_path):
    db = str(tmp_path / "m8.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book(BOOK, "书", "/tmp/b.txt")
    from storage import identity

    with repo.transaction():
        identity.register_legacy_identity(repo._connect(), BOOK)
    yield repo
    repo.close()
    store.close()


def _identity(repo) -> dict:
    return repo.get_book_identity(BOOK)


def _chunk(seq: int, text: str = "正文内容。", chapter: int = 0) -> AnalysisChunk:
    return AnalysisChunk(
        chunk_id=f"{BOOK}:c{seq}",
        book_id=BOOK,
        chapter_id=1,
        chapter_index=chapter,
        sequence=seq,
        text=text,
        global_start=0,
        global_end=len(text),
    )


def _scope(repo, chapter: int = 0, seq: int = 0) -> RetrievalScope:
    identity = _identity(repo)
    return RetrievalScope(
        BOOK,
        identity["current_revision_id"],
        identity["current_chunk_plan_id"],
        chapter,
        seq,
    )


def _publish(repo, seq: int = 0) -> int:
    identity = _identity(repo)
    chunk_id = f"{BOOK}:c{seq}"
    attempt_id = repo.create_attempt(
        BOOK,
        identity["current_revision_id"],
        identity["current_chunk_plan_id"],
        chunk_id,
        verdict="ok",
    )
    repo.publish_effective(
        BOOK,
        identity["current_revision_id"],
        identity["current_chunk_plan_id"],
        chunk_id,
        attempt_id,
    )
    return attempt_id


def _effective_attempt(repo, seq: int = 0) -> int:
    """同一块的多次发布只保留最后一个 attempt 为有效来源，知识要挂在那上面。"""
    identity = _identity(repo)
    row = repo.get_effective_result(
        BOOK,
        identity["current_revision_id"],
        identity["current_chunk_plan_id"],
        f"{BOOK}:c{seq}",
    )
    if row is not None:
        return int(row["attempt_id"])
    return _publish(repo, seq)


def _fact(repo, content: str, priority: int = 5, seq: int = 0, item_type: str = "fact"):
    attempt_id = _effective_attempt(repo, seq)
    identity = _identity(repo)
    repo.upsert_memory_item(
        MemoryItem(
            book_id=BOOK,
            item_type=item_type,
            content=content,
            priority=priority,
            last_used_chunk=seq,
            source_chapter=0,
            source_chunk_sequence=seq,
            source_chunk_id=f"{BOOK}:c{seq}",
            source_revision_id=identity["current_revision_id"],
            source_chunk_plan_id=identity["current_chunk_plan_id"],
            source_attempt_id=attempt_id,
        )
    )


def _character(repo, name: str, chapter: int = 0, **fields) -> int:
    cid = repo.get_or_create_character(
        BOOK, name, canonical_name=name, first_seen_chapter=chapter
    )
    if fields:
        repo.update_character(cid, **fields)
    return cid


def _relationship(repo, a: int, b: int, relationship_type: str = "恋人", seq: int = 0):
    attempt_id = _effective_attempt(repo, seq)
    identity = _identity(repo)
    repo.save_relationship(
        book_id=BOOK,
        character_a=a,
        character_b=b,
        relationship_type=relationship_type,
        status="相认",
        confidence=0.9,
        source_segment_id=None,
        first_seen_chapter=0,
        source_revision_id=identity["current_revision_id"],
        source_chunk_plan_id=identity["current_chunk_plan_id"],
        source_attempt_id=attempt_id,
    )


def test_case7_cold_character_wake(env):
    """case7：Block 1 出现 → Block 100 唤醒召回。"""
    repo = env
    mm = MemoryManager(repo, BOOK, wake_window=5)
    tie = _character(repo, "铁柱", last_seen="1", status="cold", summary="老铁匠")

    snapshot = mm.retrieve(
        _chunk(1, "铁柱蹲在墙根下。"),
        NarrativeState(),
        [ActiveCharacter(character_id=tie, name="铁柱")],
        _scope(repo, 0, 1),
    )
    assert snapshot.active_ids() == [tie]
    mm.after_chunk(1, snapshot.active_ids())
    assert repo.get_character(tie)["last_seen"] == "1"

    for seq in range(2, 100):
        mm.after_chunk(seq, [])
    assert repo.get_character(tie)["status"] == "cold"
    assert repo.get_character(tie) is not None, "cold 数据不删除"

    snapshot100 = mm.retrieve(
        _chunk(100, "山门前的石阶上，一个佝偻的身影拄着铁拐，正是铁柱。"),
        NarrativeState(),
        [],
        _scope(repo, 0, 100),
    )
    assert tie in snapshot100.active_ids()
    assert any("铁柱" in line for line in snapshot100.retrieved_memory)
    assert repo.get_character(tie)["status"] == "active"


def test_known_name_scan_wakes_cold_character(env):
    repo = env
    mm = MemoryManager(repo, BOOK, wake_window=2)
    cid = _character(repo, "丁铃铛", last_seen="0", status="cold")
    snapshot = mm.retrieve(
        _chunk(10, "丁铃铛站在人群里。"), NarrativeState(), [], _scope(repo, 0, 10)
    )
    assert cid in snapshot.active_ids()
    assert any("丁铃铛" in line for line in snapshot.retrieved_memory)


def test_pinned_character_always_active(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    cid = _character(repo, "李耀", pinned=1, last_seen="0", status="cold")
    snapshot = mm.retrieve(_chunk(5, "无关内容。"), NarrativeState(), [], _scope(repo, 0, 5))
    assert cid in snapshot.active_ids()

    before = repo.get_character(cid)
    other = _character(repo, "路人甲", last_seen="0", status="active")
    mm.after_chunk(50, [])

    after = repo.get_character(cid)
    assert after["last_seen"] == before["last_seen"], "pin 角色不应被 after_chunk 刷新"
    assert after["appearance_count"] == before["appearance_count"]
    assert repo.get_character(other)["status"] == "cold"


def test_facts_and_relationships_injected(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    a = _character(repo, "李耀")
    b = _character(repo, "丁铃铛")
    _fact(repo, "李耀是天玄门弟子", priority=10, seq=0)
    _fact(repo, "乱葬岗闹妖物", priority=4, seq=0, item_type="event")
    _relationship(repo, a, b, "恋人")

    state = NarrativeState(important_facts=["已知道的事实"])
    snapshot = mm.retrieve(
        _chunk(1, "正文。"),
        state,
        [ActiveCharacter(character_id=a, name="李耀"), ActiveCharacter(character_id=b, name="丁铃铛")],
        _scope(repo, 0, 1),
    )
    lines = "\n".join(snapshot.retrieved_memory)
    assert "李耀是天玄门弟子" in lines
    assert "乱葬岗闹妖物" in lines
    assert "恋人" in lines
    assert "已知道的事实" not in lines, "state 已知事实去重"


def test_fact_dedupe_across_chunks(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    _fact(repo, "唯一事实", priority=9, seq=0)
    s1 = mm.retrieve(_chunk(1, "x"), NarrativeState(), [], _scope(repo, 0, 1))
    s2 = mm.retrieve(
        _chunk(2, "x"), NarrativeState(important_facts=["唯一事实"]), [], _scope(repo, 0, 2)
    )
    assert any("唯一事实" in line for line in s1.retrieved_memory)
    assert not any("唯一事实" in line for line in s2.retrieved_memory)


def test_active_character_limit(env):
    repo = env
    mm = MemoryManager(repo, BOOK, active_character_limit=3)
    for i in range(10):
        _character(repo, f"角色{i}", last_seen=str(i))
    snapshot = mm.retrieve(
        _chunk(5, "角色1角色2角色3角色4角色5"), NarrativeState(), [], _scope(repo, 0, 5)
    )
    assert len(snapshot.active_characters) <= 3


def test_retrieved_memory_line_limit(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    for i in range(20):
        _fact(repo, f"事实{i}", priority=10 - i, seq=0)
    snapshot = mm.retrieve(_chunk(1, "x"), NarrativeState(), [], _scope(repo, 0, 1), max_lines=5)
    assert len(snapshot.retrieved_memory) <= 5


def test_cold_data_not_lost_in_db(env):
    repo = env
    mm = MemoryManager(repo, BOOK, wake_window=2)
    cid = _character(repo, "张三", last_seen="0")
    _fact(repo, "历史事实", priority=1, seq=0)
    for seq in range(1, 50):
        mm.after_chunk(seq, [])
    assert repo.get_character(cid)["status"] == "cold"
    assert len(repo.get_memory_items(BOOK)) == 1, "记忆条目不被删除"
    mm.retrieve(_chunk(60, "张三推门进来。"), NarrativeState(), [], _scope(repo, 0, 60))
    assert repo.get_character(cid)["status"] == "active"
    assert int(repo.get_character(cid)["last_seen"]) == 60


def test_appearance_count_increments(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    cid = _character(repo, "李四", last_seen="0")
    mm.after_chunk(1, [cid])
    mm.after_chunk(2, [cid])
    char = repo.get_character(cid)
    assert char["last_seen"] == "2"
    assert char["appearance_count"] == 2


def test_retrieve_requires_scope(env):
    repo = env
    mm = MemoryManager(repo, BOOK)
    with pytest.raises(ScopeError):
        mm.retrieve(_chunk(0, "x"), NarrativeState(), [], None)  # type: ignore[arg-type]
    with pytest.raises(ScopeError):
        RetrievalScope("", "r", "p", 0, 0)
    with pytest.raises(ScopeError):
        mm.retrieve(
            _chunk(0, "x"),
            NarrativeState(),
            [],
            RetrievalScope("other-book", "r", "p", 0, 0),
        )
