# -*- coding: utf-8 -*-
"""M8 验收：Memory Compression / Retrieval（Active/Cold 分层、
case7 沉睡角色唤醒、预算约束、cold 数据不丢）。"""
import pytest

from analysis_pipeline.memory_manager import MemoryManager
from analysis_pipeline.models import (
    ActiveCharacter,
    AnalysisChunk,
    MemoryItem,
    NarrativeState,
)
from character_engine.character_store import CharacterStore
from storage.repository import AnalysisRepository


@pytest.fixture
def env(tmp_path):
    db = str(tmp_path / "m8.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    store.add_book("b1", "书", "/tmp/b.txt")
    yield repo
    repo.close()
    store.close()


def _chunk(seq: int, text: str = "正文内容。") -> AnalysisChunk:
    return AnalysisChunk(
        chunk_id=f"b1:c{seq}",
        book_id="b1",
        chapter_id=1,
        chapter_index=0,
        sequence=seq,
        text=text,
        global_start=0,
        global_end=len(text),
    )


def test_case7_cold_character_wake(env):
    """case7：Block 1 出现 → Block 100 唤醒召回。"""
    repo = env
    mm = MemoryManager(repo, "b1", wake_window=5)
    tie = repo.get_or_create_character("b1", "铁柱", canonical_name="铁柱")
    repo.update_character(tie, last_seen="1", status="cold", summary="老铁匠")

    # Block 1：铁柱在活跃角色中
    snapshot = mm.retrieve(
        _chunk(1, "铁柱蹲在墙根下。"),
        NarrativeState(),
        [ActiveCharacter(character_id=tie, name="铁柱")],
    )
    assert snapshot.active_ids() == [tie]
    mm.after_chunk(1, snapshot.active_ids())
    assert repo.get_character(tie)["last_seen"] == "1"

    # Block 2-99：铁柱未出现 → cold（数据不丢）
    for seq in range(2, 100):
        mm.after_chunk(seq, [])
    assert repo.get_character(tie)["status"] == "cold"
    assert repo.get_character(tie) is not None, "cold 数据不删除"

    # Block 100：文本中出现「铁柱」→ 唤醒并注入 retrieved_memory
    snapshot100 = mm.retrieve(
        _chunk(100, "山门前的石阶上，一个佝偻的身影拄着铁拐，正是铁柱。"),
        NarrativeState(),
        [],
    )
    assert tie in snapshot100.active_ids()
    assert any("铁柱" in line for line in snapshot100.retrieved_memory)
    assert repo.get_character(tie)["status"] == "active"


def test_known_name_scan_wakes_cold_character(env):
    repo = env
    mm = MemoryManager(repo, "b1", wake_window=2)
    cid = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    repo.update_character(cid, last_seen="0", status="cold")
    snapshot = mm.retrieve(_chunk(10, "丁铃铛站在人群里。"), NarrativeState(), [])
    assert cid in snapshot.active_ids()
    assert any("丁铃铛" in line for line in snapshot.retrieved_memory)


def test_pinned_character_always_active(env):
    repo = env
    mm = MemoryManager(repo, "b1")
    cid = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    repo.update_character(cid, pinned=1, last_seen="0", status="cold")
    snapshot = mm.retrieve(_chunk(5, "无关内容。"), NarrativeState(), [])
    assert cid in snapshot.active_ids()

    # pin 角色不参与 cold 扫描（查询带 pinned = 0）：未出现在 active_ids 时
    # 既不被刷新 last_seen，也不被改状态。
    before = repo.get_character(cid)
    other = repo.get_or_create_character("b1", "路人甲", canonical_name="路人甲")
    repo.update_character(other, last_seen="0", status="active")
    mm.after_chunk(50, [])

    after = repo.get_character(cid)
    assert after["last_seen"] == before["last_seen"], "pin 角色不应被 after_chunk 刷新"
    assert after["appearance_count"] == before["appearance_count"]
    # 对照组：非 pin 且长期未出现 → 转 cold（证明 sweep 本身有效）
    assert repo.get_character(other)["status"] == "cold"


def test_facts_and_relationships_injected(env):
    repo = env
    mm = MemoryManager(repo, "b1")
    a = repo.get_or_create_character("b1", "李耀", canonical_name="李耀")
    b = repo.get_or_create_character("b1", "丁铃铛", canonical_name="丁铃铛")
    repo.upsert_memory_item(
        MemoryItem(book_id="b1", item_type="fact", content="李耀是天玄门弟子", priority=10)
    )
    repo.upsert_memory_item(
        MemoryItem(book_id="b1", item_type="event", content="乱葬岗闹妖物", priority=4)
    )
    repo.save_relationship(
        book_id="b1", character_a=a, character_b=b,
        relationship_type="恋人", status="相认", confidence=0.9,
        source_segment_id=None,
    )
    state = NarrativeState(important_facts=["已知道的事实"])
    snapshot = mm.retrieve(
        _chunk(0, "正文。"),
        state,
        [ActiveCharacter(character_id=a, name="李耀"), ActiveCharacter(character_id=b, name="丁铃铛")],
    )
    lines = "\n".join(snapshot.retrieved_memory)
    assert "李耀是天玄门弟子" in lines
    assert "乱葬岗闹妖物" in lines
    assert "恋人" in lines
    assert "已知道的事实" not in lines, "state 已知事实去重"


def test_fact_dedupe_across_chunks(env):
    repo = env
    mm = MemoryManager(repo, "b1")
    repo.upsert_memory_item(
        MemoryItem(book_id="b1", item_type="fact", content="唯一事实", priority=9)
    )
    s1 = mm.retrieve(_chunk(0, "x"), NarrativeState(), [])
    s2 = mm.retrieve(_chunk(1, "x"), NarrativeState(important_facts=["唯一事实"]), [])
    assert any("唯一事实" in l for l in s1.retrieved_memory)
    assert not any("唯一事实" in l for l in s2.retrieved_memory)


def test_active_character_limit(env):
    repo = env
    mm = MemoryManager(repo, "b1", active_character_limit=3)
    ids = []
    for i in range(10):
        ids.append(repo.get_or_create_character("b1", f"角色{i}", canonical_name=f"角色{i}"))
        repo.update_character(ids[-1], last_seen=str(i))
    snapshot = mm.retrieve(_chunk(5, "角色1角色2角色3角色4角色5"), NarrativeState(), [])
    assert len(snapshot.active_characters) <= 3


def test_retrieved_memory_line_limit(env):
    repo = env
    mm = MemoryManager(repo, "b1")
    for i in range(20):
        repo.upsert_memory_item(
            MemoryItem(book_id="b1", item_type="fact", content=f"事实{i}", priority=10 - i)
        )
    snapshot = mm.retrieve(_chunk(0, "x"), NarrativeState(), [], max_lines=5)
    assert len(snapshot.retrieved_memory) <= 5


def test_cold_data_not_lost_in_db(env):
    repo = env
    mm = MemoryManager(repo, "b1", wake_window=2)
    cid = repo.get_or_create_character("b1", "张三", canonical_name="张三")
    repo.update_character(cid, last_seen="0")
    repo.upsert_memory_item(
        MemoryItem(book_id="b1", item_type="fact", content="历史事实", priority=1)
    )
    for seq in range(1, 50):
        mm.after_chunk(seq, [])
    assert repo.get_character(cid)["status"] == "cold"
    assert len(repo.get_memory_items("b1")) == 1, "记忆条目不被删除"
    # 再次出现 → 恢复 active
    mm.retrieve(_chunk(60, "张三推门进来。"), NarrativeState(), [])
    assert repo.get_character(cid)["status"] == "active"
    assert int(repo.get_character(cid)["last_seen"]) == 60


def test_appearance_count_increments(env):
    repo = env
    mm = MemoryManager(repo, "b1")
    cid = repo.get_or_create_character("b1", "李四", canonical_name="李四")
    repo.update_character(cid, last_seen="0")
    mm.after_chunk(1, [cid])
    mm.after_chunk(2, [cid])
    char = repo.get_character(cid)
    assert char["last_seen"] == "2"
    assert char["appearance_count"] == 2
