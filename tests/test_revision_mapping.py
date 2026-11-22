# -*- coding: utf-8 -*-
"""P2-02：规范修订登记、重复导入复用与人工数据映射。

硬约束：
- 同一输入重复导入不重建修订（确定性 ID + 结构幂等）；
- legacy 修订内容只读，不被改写；
- 重复对白不按文本合并（有多个候选就进待确认队列）；
- 人工归属与阅读进度不静默丢失，映射不确定时保留原记录并排队。
"""
from __future__ import annotations

import pytest

BOOK_ID = "book-rev"
SIMPLE_TEXT = (
    "第一章 起\n\n"
    "风从山口灌下来。\n\n"
    "“走吧。”老人说。\n"
)
PREFACE_TEXT = (
    "《残卷》\n\n"
    "第一章 起\n\n"
    "风从山口灌下来。\n\n"
    "“走吧。”老人说。\n\n"
    "第二章 落\n\n"
    "雪停了。\n"
)
# 短段「嗯。」会被 legacy 解析丢弃 → 规范结构里的段落序号整体后移，
# 章内三段同文本对白因此出现多个候选：这正是不能按文本合并的场景。
REPEATED_TEXT = (
    "第一章 好\n\n"
    "嗯。\n\n"
    "“好呀。”她说。\n\n"
    "“好呀。”她说。\n\n"
    "“好呀。”她说。\n"
)


class Env:
    def __init__(self, tmp_path, text: str):
        from character_engine.character_store import CharacterStore
        from storage.repository import AnalysisRepository

        self.text = text
        self.db_path = str(tmp_path / "store.db")
        self.store = CharacterStore(self.db_path)
        self.store.init_db()
        self.repo = AnalysisRepository(self.db_path)
        path = tmp_path / "book.txt"
        path.write_text(text, encoding="utf-8")
        self.filepath = str(path)
        assert self.store.add_book(BOOK_ID, "修订样本", self.filepath)

    def sync_legacy(self):
        from services.analysis_service import parse_book_text

        return self.repo.sync_book_structure(BOOK_ID, parse_book_text(self.text))

    def sync_canonical(self):
        from text_processor import canonical

        return self.repo.sync_canonical_revision(BOOK_ID, canonical.parse(self.text))

    def close(self):
        self.repo.close()
        self.store.close()


@pytest.fixture()
def env(tmp_path):
    created: list[Env] = []

    def factory(text: str) -> Env:
        item = Env(tmp_path, text)
        created.append(item)
        return item

    yield factory
    for item in created:
        item.close()


def _revisions(instance: Env, kind: str) -> list[dict]:
    return instance.repo._rows(
        "SELECT * FROM text_revisions WHERE book_id = ? AND revision_kind = ?",
        (BOOK_ID, kind),
    )


def test_repeated_import_reuses_revision(env):
    instance = env(SIMPLE_TEXT)
    instance.sync_legacy()

    first = instance.sync_canonical()
    assert first["created"] is True
    assert first["revision_id"].startswith("canonical:canonical-v1:")
    assert first["structure"]["paragraphs"] > 0

    second = instance.sync_canonical()
    assert second["created"] is False
    assert second["structure_written"] is False
    assert second["revision_id"] == first["revision_id"]

    assert len(_revisions(instance, "canonical")) == 1, "重复导入不能产生第二条修订"
    rows = instance.repo._rows(
        "SELECT COUNT(*) AS n FROM revision_paragraphs WHERE revision_id = ?",
        (first["revision_id"],),
    )
    assert rows[0]["n"] == first["structure"]["paragraphs"]


def test_canonical_revision_keeps_what_legacy_dropped(env):
    instance = env(REPEATED_TEXT)
    instance.sync_legacy()

    legacy_chapters = instance.repo.get_chapters(BOOK_ID)
    legacy_segments = instance.repo.get_segments(BOOK_ID)
    legacy_texts = {row["text"] for row in legacy_segments}
    assert "嗯。" not in legacy_texts, "前提：legacy 解析会丢掉 1 字短段"

    result = instance.sync_canonical()
    revision_id = result["revision_id"]
    structure = instance.repo.get_revision_chapter(revision_id, 0)
    paragraph_texts = set()
    for paragraph in structure["paragraphs"]:
        paragraph_texts.add(
            _slice(instance, revision_id, paragraph["start_offset"], paragraph["end_offset"])
        )
    assert "嗯。" in paragraph_texts, "规范修订必须保留短段"

    # legacy 结构没被改写
    assert instance.repo.get_chapters(BOOK_ID) == legacy_chapters
    assert instance.repo.get_segments(BOOK_ID) == legacy_segments


def _slice(instance: Env, revision_id: str, start: int, end: int) -> str:
    from text_processor import canonical

    return canonical.parse(instance.text).text[start:end]


def test_exact_mapping_when_structure_matches(env):
    instance = env(SIMPLE_TEXT)
    instance.sync_legacy()
    result = instance.sync_canonical()

    stats = result["mapping"]["stats"]
    assert stats["pending"] == 0
    assert stats["exact"] > 0

    bindings = instance.repo._rows(
        """SELECT * FROM revision_mappings WHERE book_id = ? AND to_revision_id = ?""",
        (BOOK_ID, result["revision_id"]),
    )
    assert len(bindings) == 1
    assert '"exact"' in bindings[0]["stats_json"]


def test_repeated_dialogue_is_not_merged_by_text(env):
    instance = env(REPEATED_TEXT)
    instance.sync_legacy()
    result = instance.sync_canonical()

    assert result["mapping"]["stats"]["mapped"] == 0, "重复对白不能按文本映射成一段"
    pending = instance.repo.list_revision_pending(BOOK_ID, result["revision_id"])
    assert [row for row in pending if row["kind"] == "segment"], "歧义必须进待确认队列"
    assert all(row["reason"] == "ambiguous" for row in pending if row["kind"] == "segment")

    # 每条待确认记录都列出 3 个同文本候选：是「多候选」而不是「没找到」。
    import json

    candidate_lists = [
        json.loads(row["candidates_json"])
        for row in pending
        if row["kind"] == "segment"
    ]
    assert candidate_lists
    assert max(len(items) for items in candidate_lists) == 3
    # 歧义没有被强行选定：没有任何绑定把重复对白指向新位置。
    bindings = instance.repo.list_override_bindings(BOOK_ID, result["revision_id"])
    assert bindings == []


def test_manual_override_kept_and_bound(env):
    from services.manual_overrides import ManualOverrideService

    instance = env(SIMPLE_TEXT)
    instance.sync_legacy()
    service = ManualOverrideService(instance.repo)
    overrides_before = instance.repo.list_manual_overrides(BOOK_ID)
    service.set_speaker(BOOK_ID, "ch0:p2:s0", None)
    overrides_before = instance.repo.list_manual_overrides(BOOK_ID)
    assert overrides_before and overrides_before[0]["target_id"] == "ch0:p2:s0"

    result = instance.sync_canonical()
    overrides_after = instance.repo.list_manual_overrides(BOOK_ID)
    assert overrides_after == overrides_before, "映射不能改写或删除人工覆盖"

    bindings = instance.repo.list_override_bindings(BOOK_ID, result["revision_id"])
    assert len(bindings) == 1
    assert bindings[0]["resolution"] == "exact"
    assert (bindings[0]["chapter_index"], bindings[0]["para_index"], bindings[0]["span_index"]) == (0, 2, 0)


def test_ambiguous_override_is_queued_not_dropped(env):
    from services.manual_overrides import ManualOverrideService

    instance = env(REPEATED_TEXT)
    instance.sync_legacy()
    service = ManualOverrideService(instance.repo)
    service.set_speaker(BOOK_ID, "ch0:p1:s0", None)

    result = instance.sync_canonical()
    bindings = instance.repo.list_override_bindings(BOOK_ID, result["revision_id"])
    assert len(bindings) == 1
    assert bindings[0]["resolution"] == "pending"
    assert bindings[0]["chapter_index"] is None

    pending = instance.repo.list_revision_pending(BOOK_ID, result["revision_id"])
    assert any(row["kind"] == "override" and row["from_ref"] == "ch0:p1:s0" for row in pending)
    assert instance.repo.list_manual_overrides(BOOK_ID), "原覆盖记录必须保留"


def test_progress_maps_through_preface_shift(env):
    instance = env(PREFACE_TEXT)
    instance.sync_legacy()
    assert [row["title"] for row in instance.repo.get_chapters(BOOK_ID)] == ["第一章 起", "第二章 落"]

    instance.store.update_position(BOOK_ID, 1, 4)
    result = instance.sync_canonical()

    # 规范修订多出「序言」一章，第二章的序号从 1 变成 2。
    assert result["progress"]["resolution"] == "exact"
    assert result["progress"]["chapter_index"] == 2
    assert result["progress"]["chunk_index"] == 4
    row = instance.repo._rows(
        "SELECT * FROM revision_progress WHERE book_id = ? AND revision_id = ?",
        (BOOK_ID, result["revision_id"]),
    )[0]
    assert row["source_position"] == "1,4"


def test_unmappable_progress_is_pending(env):
    instance = env(PREFACE_TEXT)
    instance.sync_legacy()
    instance.store.update_position(BOOK_ID, 0, 0)
    result = instance.sync_canonical()

    # 直接对新修订的章标题改名，模拟「同一原文换了标题」的映射失败场景。
    instance.repo._rows(
        "UPDATE revision_chapters SET title = '改名了' WHERE revision_id = ? AND chapter_index = 1",
        (result["revision_id"],),
    )
    from storage import revisions

    with instance.repo.transaction():
        conn = instance.repo._connect()
        progress = revisions.map_progress(
            conn,
            BOOK_ID,
            result["from_revision_id"],
            result["revision_id"],
        )
    assert progress["resolution"] == "pending"
    assert progress["chapter_index"] is None
    pending = instance.repo.list_revision_pending(BOOK_ID, result["revision_id"])
    assert any(row["kind"] == "progress" and row["reason"] == "no_candidate" for row in pending)


def test_legacy_revision_is_not_rewritten(env):
    instance = env(SIMPLE_TEXT)
    instance.sync_legacy()
    legacy_id = instance.repo.get_book_identity(BOOK_ID)["current_revision_id"]
    legacy_before = instance.repo.get_revision(legacy_id)
    assert legacy_before["revision_kind"] == "legacy"

    result = instance.sync_canonical()

    legacy_after = instance.repo.get_revision(legacy_id)
    assert legacy_after == legacy_before
    assert instance.repo.get_book_identity(BOOK_ID)["current_revision_id"] == legacy_id, (
        "P2-02 不切换 current 指针，切换是 P2-03 的显式动作"
    )
    assert instance.repo.get_revision(result["revision_id"])["revision_kind"] == "canonical"
