# -*- coding: utf-8 -*-
"""P6-03：高级关系/事件/事实抽取的逐项开关。

硬约束：
- 默认全开 → 系统提示词与计划指纹**逐字不变**（既有书籍不会被判成新计划）；
- 关闭某项 → 提示词追加禁用指令、解析层清空该字段、发布层再丢一次；
- 模型「不听话」时禁用项也不能写进知识库（memory_items / relationships）。
"""
from __future__ import annotations

import json
import uuid

import pytest

from analysis_pipeline import budget
from analysis_pipeline.analyzer import (
    _SYSTEM_PROMPT,
    Analyzer,
    ExtractionFlags,
    build_system_prompt,
)
from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH
from tests.test_pipeline import _scripted_post

_BASE_PLAN = dict(
    model="m",
    prompt_version="speaker-v1.1",
    analyzer_version="0.2",
    chunk_target_size=1000,
    chunk_min_size=500,
    chunk_max_size=2000,
    overlap_size=100,
    budget_tokens=12000,
    output_reserve_tokens=1000,
    token_per_char=1.0,
    active_character_limit=8,
)

_EXTRA = {
    "events": ["事件甲：渡口封闭"],
    "facts": ["事实乙：陈伯本名陈五"],
    "relationship_updates": [
        {
            "character_a": "张三",
            "character_b": "李四",
            "relationship_type": "师徒",
            "status": "相处",
        }
    ],
}


def _tap_llm(monkeypatch, extra: dict):
    """在 _scripted_post 的完美应答上追加知识字段（模拟模型不听话）。"""
    import character_engine.llm_analyzer as mod

    original = mod.httpx.post

    def wrapper(url, json=None, headers=None, timeout=None):
        resp = original(url, json=json, headers=headers, timeout=timeout)
        data = resp.json()
        payload = json_module.loads(data["message"]["content"])
        payload.update(extra)
        data["message"]["content"] = json_module.dumps(payload, ensure_ascii=False)

        class Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return data

        return Resp()

    monkeypatch.setattr(mod.httpx, "post", wrapper)


import json as json_module  # noqa: E402  (tap 里用到)


# ── 提示词与计划指纹：默认路径零漂移 ─────────────────────────────


def test_default_prompt_is_byte_identical():
    assert build_system_prompt(ExtractionFlags()) == _SYSTEM_PROMPT


def test_disabled_flag_appends_directive_only_for_that_field():
    prompt = build_system_prompt(ExtractionFlags(facts=False))
    assert prompt.startswith(_SYSTEM_PROMPT)
    assert "禁用以下输出字段：facts" in prompt

    both = build_system_prompt(ExtractionFlags(facts=False, relationships=False))
    assert "relationship_updates" in both and "facts" in both
    assert "events" not in both.split("禁用以下输出字段：")[1]


def test_plan_fingerprint_unchanged_when_all_enabled():
    base = budget.plan_fingerprint(budget.plan_config(**_BASE_PLAN))
    all_on = budget.plan_fingerprint(
        budget.plan_config(
            **_BASE_PLAN,
            extraction={"facts": True, "events": True, "relationships": True},
        )
    )
    assert base == all_on, "默认全开不能改变计划指纹（否则历史书籍被误判为新计划）"

    off = budget.plan_fingerprint(
        budget.plan_config(
            **_BASE_PLAN,
            extraction={"facts": False, "events": True, "relationships": True},
        )
    )
    assert off != base, "关掉抽取项会改变提示词，必须生成新计划"


def test_flags_from_settings_default_on():
    assert ExtractionFlags.from_settings({}) == ExtractionFlags()
    flags = ExtractionFlags.from_settings({"extract_facts": "off", "extract_events": "on"})
    assert flags.facts is False and flags.events is True
    assert flags.relationships is True


# ── 解析层：模型不听话也要清空 ───────────────────────────────────


def test_analyzer_masks_disabled_fields_even_if_model_returns_them():
    payload = {
        "block_summary": "块",
        "scenes": [],
        "dialogues": [],
        "new_characters": [],
        "character_updates": [],
        "relationship_updates": [{"character_a": "甲", "character_b": "乙"}],
        "events": ["事件"],
        "facts": ["事实"],
    }

    def call_llm(messages, system_prompt="", timeout_sec=0):
        return payload

    analyzer = Analyzer(call_llm, extraction=ExtractionFlags(facts=False))
    result = analyzer.analyze_chunk(_context(), "正文", [])
    assert result["facts"] == []
    assert result["events"] == ["事件"]
    assert result["relationship_updates"], "未禁用的字段必须保留"


def _context():
    from analysis_pipeline.models import AnalysisChunk, ContextWindow

    chunk = AnalysisChunk(
        chunk_id="b:c0",
        book_id="b",
        chapter_id=1,
        chapter_index=0,
        sequence=0,
        text="正文",
        global_start=0,
        global_end=2,
    )
    return ContextWindow(chunk=chunk)


# ── 发布层：禁用项不落库 ─────────────────────────────────────────


def _run_book(tmp_path, monkeypatch, settings: dict) -> dict:
    db = str(tmp_path / "p6-03.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    novel = tmp_path / "novel.txt"
    novel.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(novel))
    _scripted_post(monkeypatch, {g.text: g for g in GROUND_TRUTH})
    _tap_llm(monkeypatch, _EXTRA)
    service = AnalysisService.build(
        store,
        repo,
        {"llm_mode": "ollama", **settings},
        chunk_target_size=200,
        chunk_min_size=100,
        chunk_max_size=400,
    )
    try:
        service.analyze_book(book_id)
        facts = [
            r
            for r in repo.get_memory_items(book_id, limit=10000)
            if r["item_type"] == "fact"
        ]
        events = [
            r
            for r in repo.get_memory_items(book_id, limit=10000)
            if r["item_type"] == "event"
        ]
        return {
            "facts": [r["content"] for r in facts],
            "events": [r["content"] for r in events],
            "relationships": repo.get_relationships(book_id),
        }
    finally:
        repo.close()
        store.close()


def test_disabled_extraction_is_not_written(tmp_path, monkeypatch):
    stats = _run_book(
        tmp_path,
        monkeypatch,
        {"extract_facts": "off", "extract_relationships": "off"},
    )
    assert "事实乙：陈伯本名陈五" not in stats["facts"], "禁用的 facts 不得落库"
    assert "事件甲：渡口封闭" in stats["events"], "未禁用的 events 照常落库"
    assert stats["relationships"] == [], "禁用的 relationship_updates 不得落库"


def test_enabled_extraction_is_written(tmp_path, monkeypatch):
    stats = _run_book(tmp_path, monkeypatch, {})
    assert "事实乙：陈伯本名陈五" in stats["facts"]
    assert "事件甲：渡口封闭" in stats["events"]
    assert stats["relationships"], "默认全开时关系照旧落库"
