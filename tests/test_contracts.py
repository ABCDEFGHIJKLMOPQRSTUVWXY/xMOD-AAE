# -*- coding: utf-8 -*-
"""P0-05：契约 fixtures 与真实 DTO / 前端类型的一致性。

三类检查：
1. 现状 fixture ↔ 后端真实输出（ReaderService.build_chapter_view）；
2. 现状 fixture ↔ 前端 TypeScript 接口字段（web/src/api/types.ts）；
3. 草案 fixture 的最小承诺（播放四标识、错误 code 集合、密钥不回显）。

草案 fixture 只固定「最小必备字段」，等 P3 实现后再升级为真实 DTO 对拍。
"""
from __future__ import annotations

import json
import os
import re

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT_DIR = os.path.join(REPO_ROOT, "docs", "contracts")
TS_TYPES = os.path.join(REPO_ROOT, "web", "src", "api", "types.ts")

DOCUMENTED_ERROR_CODES = {
    "invalid_request",
    "unauthorized",
    "not_found",
    "conflict",
    "provider_unavailable",
    "provider_timeout",
    "internal",
    "cancelled",
}


def _fixture(name: str) -> dict:
    with open(os.path.join(CONTRACT_DIR, "fixtures", name), encoding="utf-8") as f:
        return json.load(f)


def _ts_fields(interface: str) -> set[str]:
    with open(TS_TYPES, encoding="utf-8") as f:
        text = f.read()
    match = re.search(r"export interface " + interface + r"\s*\{(.*?)\n\}", text, re.S)
    assert match, f"types.ts 里找不到 interface {interface}"
    return set(re.findall(r"^\s{2}(\w+)\??:", match.group(1), re.M))


def test_chapter_view_fixture_matches_backend_output(tmp_path):
    from server.deps import init_deps
    from server.reader_service import ReaderService
    from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store

    db_path = str(tmp_path / "store.db")
    ctx = seed_analyzed_store(db_path, str(tmp_path))
    deps = init_deps(
        db_path=db_path,
        cache_dir=str(tmp_path / "cache"),
        store=ctx["store"],
    )
    try:
        view = ReaderService(deps).build_chapter_view(BOOK_ID, 0)
    finally:
        for closer in (getattr(deps, "analysis_repo", None), ctx.get("store")):
            if closer is not None:
                closer.close()

    fixture = _fixture("chapter_view.v1.json")
    assert set(fixture) == set(view)
    assert set(fixture["paragraphs"][0]) == set(view["paragraphs"][0])
    assert set(fixture["paragraphs"][0]["segments"][0]) == set(
        view["paragraphs"][0]["segments"][0]
    )
    assert set(fixture["chunks"][0]) == set(view["chunks"][0])


def test_chapter_view_fixture_matches_frontend_type():
    assert set(_fixture("chapter_view.v1.json")) == _ts_fields("ChapterView")


def test_analysis_job_fixture_matches_frontend_type():
    fixture = _fixture("analysis_job.v1.json")
    fields = _ts_fields("AnalysisStatus")
    assert set(fixture) <= fields, f"fixture 出现前端类型里没有的字段：{set(fixture) - fields}"
    assert {"state", "phase", "jobId", "resultCount"} <= set(fixture)


def test_playback_instruction_declares_all_four_identifiers():
    fixture = _fixture("playback_instruction.v1.json")
    for key in ("sessionId", "generation", "playRequestId", "audioChunkId"):
        assert fixture.get(key) not in (None, ""), f"草案播放指令缺少 {key}"


def test_error_fixture_uses_documented_codes():
    fixture = _fixture("error.v1.json")
    assert set(fixture) == {"code", "message", "retryable", "entityId"}
    assert fixture["code"] in DOCUMENTED_ERROR_CODES
    assert isinstance(fixture["retryable"], bool)


def test_settings_patch_fixture_never_echoes_secret():
    fixture = _fixture("settings_patch.v1.json")
    assert set(fixture) == {"request", "response"}
    assert "settings" in fixture["request"]
    response = fixture["response"]
    assert set(response) == {"applied", "rejected", "settings"}
    assert response["settings"]["llm_api_key"] == "", "密钥只允许写，不允许回显"
    assert response["settings"]["has_llm_api_key"] is True
