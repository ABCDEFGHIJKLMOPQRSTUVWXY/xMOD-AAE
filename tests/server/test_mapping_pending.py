# -*- coding: utf-8 -*-
"""P4-06：迁移待确认项的投影（不隐藏、不按文本猜）。"""
from __future__ import annotations

from services.mapping_service import MappingPendingService


class _Repo:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple] = []

    def list_revision_pending(self, book_id, revision_id=None):
        self.calls.append((book_id, revision_id))
        return self.rows


def _row(**overrides):
    base = {
        "id": 7,
        "kind": "segment",
        "from_ref": "ch2:p5:s1|99",
        "candidates_json": '["ch2:p5:s1", "ch2:p6:s0"]',
        "reason": "ambiguous",
        "to_revision_id": "canonical:book:abcd",
        "created_at": "2026-11-24 12:00:00",
    }
    base.update(overrides)
    return base


def test_segment_ref_is_parsed_into_coordinates():
    service = MappingPendingService(_Repo([_row()]))
    items = service.list("b1", "canonical:book:abcd")
    assert len(items) == 1
    item = items[0]
    assert (item["chapterIndex"], item["paraIndex"], item["spanIndex"]) == (2, 5, 1)
    assert item["candidates"] == ["ch2:p5:s1", "ch2:p6:s0"]
    assert item["reason"] == "ambiguous"
    assert item["createdAt"] == "2026-11-24 12:00:00"


def test_progress_ref_keeps_chapter_and_leaves_para_span_empty():
    service = MappingPendingService(_Repo([_row(kind="progress", from_ref="4,12")]))
    item = service.list("b1")[0]
    assert item["kind"] == "progress"
    assert item["chapterIndex"] == 4
    assert item["paraIndex"] is None and item["spanIndex"] is None


def test_bad_candidates_json_degrades_to_empty_list():
    service = MappingPendingService(_Repo([_row(candidates_json="{not json")]))
    assert service.list("b1")[0]["candidates"] == []


def test_revision_filter_is_forwarded():
    repo = _Repo([])
    MappingPendingService(repo).list("b1", "rev-x")
    assert repo.calls == [("b1", "rev-x")]
