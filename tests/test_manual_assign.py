# -*- coding: utf-8 -*-
"""人工指定对白角色：迁移 / 保留 / 提示词注入 / 不覆盖。

覆盖链路：
  存储：speaker_source 列 → 重解析保留 → 清区间保留 manual
  管线：manual 归属注入【已知对白归属】提示词 → 重分析不覆盖
"""
import sqlite3
import uuid

import pytest

from analysis_pipeline.analyzer import build_analysis_prompt
from analysis_pipeline.models import AnalysisChunk, ContextWindow
from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService
from storage.migrations import CURRENT_VERSION
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH
from tests.test_pipeline import _scripted_post
from tests.test_storage import _parse_book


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


def _sync(store, repo, book_id):
    return repo.sync_book_structure(book_id, _parse_book(FULL_TEXT))


def _seg_id(row):
    return f"ch{row['chapter_index']}:p{row['para_index']}:s{row['span_index']}"


# ── 迁移 ──────────────────────────────────────────────────────────
def test_segments_has_speaker_source_column(tmp_path):
    db_path = str(tmp_path / "s.db")
    store = CharacterStore(db_path)
    store.init_db()
    store.init_db()  # 幂等
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(segments)")}
    assert "speaker_source" in cols, f"segments 缺 speaker_source 列: {cols}"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION
    conn.close()
    store.close()


# ── 存储：manual 归属保留 ──────────────────────────────────────────
def test_manual_source_preserved_through_resync(store, repo):
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    _sync(store, repo, "n1")
    seg = repo.get_dialogue_segments("n1")[0]
    cid = repo.get_or_create_character("n1", "神秘人", canonical_name="神秘人")
    repo.update_segment_attribution(seg["id"], cid, source="manual")

    _sync(store, repo, "n1")  # 重解析（sync_book_structure 删除重建）
    after = repo.resolve_segment("n1", _seg_id(seg))
    assert after is not None
    assert after["speaker_id"] == cid
    assert after["speaker_source"] == "manual"


def test_clear_range_preserves_manual_only(store, repo):
    store.add_book("n1", "测试小说A", "/tmp/novel.txt")
    _sync(store, repo, "n1")
    segs = repo.get_dialogue_segments("n1")
    manual_seg, llm_seg = segs[0], segs[1]
    cid = repo.get_or_create_character("n1", "神秘人", canonical_name="神秘人")
    repo.update_segment_attribution(manual_seg["id"], cid, source="manual")
    repo.update_segment_attribution(llm_seg["id"], cid, source="")

    ch = repo.get_chapter_by_index("n1", 0)
    repo.clear_segment_attribution_for_range(
        "n1", ch["start_offset"], ch["end_offset"]
    )
    m2 = repo.resolve_segment("n1", _seg_id(manual_seg))
    l2 = repo.resolve_segment("n1", _seg_id(llm_seg))
    assert m2["speaker_id"] == cid and m2["speaker_source"] == "manual"
    assert l2["speaker_id"] is None, "非 manual 归属应被清空"


# ── 提示词：manual 归属注入 ────────────────────────────────────────
def test_prompt_includes_manual_attributions():
    chunk = AnalysisChunk(
        chunk_id="c1", book_id="b1", chapter_id=1, chapter_index=0,
        sequence=0, text="正文", global_start=0, global_end=2,
    )
    ctx = ContextWindow(
        chunk=chunk, manual_attributions=["ch0:p0:s0 → 李耀"]
    )
    prompt = build_analysis_prompt(
        ctx, "正文", [{"segment_id": "ch0:p0:s0"}]
    )
    assert "【已知对白归属】" in prompt
    assert "ch0:p0:s0 → 李耀" in prompt


# ── 端到端：重分析注入且不覆盖 ─────────────────────────────────────
def _make_env(tmp_path, monkeypatch, capture):
    db = str(tmp_path / "eval.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    book_file = tmp_path / "novel.txt"
    book_file.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(book_file))

    _scripted_post(monkeypatch, {g.text: g for g in GROUND_TRUTH}, capture=capture)
    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama"},
        chunk_target_size=200,
        chunk_min_size=100,
        chunk_max_size=400,
    )
    return store, repo, service, book_id


def test_manual_attribution_injected_and_not_overwritten(tmp_path, monkeypatch):
    prompts: list[str] = []
    store, repo, service, book_id = _make_env(tmp_path, monkeypatch, prompts)
    try:
        service.analyze_book(book_id)

        seg = next(
            s for s in repo.get_dialogue_segments(book_id)
            if s["chapter_index"] == 0
        )
        cid = repo.get_or_create_character(book_id, "神秘人", canonical_name="神秘人")
        repo.update_segment_attribution(seg["id"], cid, source="manual")
        sid = _seg_id(seg)

        prompts.clear()
        reanalyzed = service.reanalyze_range(book_id, chapter_index=0)
        assert reanalyzed, "第一章应有 chunk 被重分析"

        injected = [p for p in prompts if "【已知对白归属】" in p]
        assert injected, "重分析提示词应包含【已知对白归属】"
        assert any(sid in p and "神秘人" in p for p in injected), (
            f"应注入 {sid} → 神秘人"
        )

        after = repo.resolve_segment(book_id, sid)
        assert after["speaker_id"] == cid, "manual 归属不应被重分析覆盖"
        assert after["speaker_source"] == "manual"
    finally:
        repo.close()
        store.close()
