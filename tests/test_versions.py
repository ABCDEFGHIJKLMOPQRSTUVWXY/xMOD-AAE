# -*- coding: utf-8 -*-
"""M10 验收：Analysis Version（创建/关联/切换/比较）。"""
import uuid

import pytest

from analysis_pipeline.analyzer import ANALYZER_VERSION, PROMPT_VERSION
from analysis_pipeline.version_manager import VersionManager
from character_engine.character_store import CharacterStore
from services.analysis_service import AnalysisService
from storage.repository import AnalysisRepository
from tests.fixtures.test_novel_a import FULL_TEXT, GROUND_TRUTH
from tests.test_pipeline import _scripted_post


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "v10.db")
    store = CharacterStore(db)
    store.init_db()
    repo = AnalysisRepository(db)
    book_id = str(uuid.uuid4())
    f = tmp_path / "novel.txt"
    f.write_text(FULL_TEXT, encoding="utf-8")
    store.add_book(book_id, "测试小说A", str(f))
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    _scripted_post(monkeypatch, gt_by_text)
    service = AnalysisService.build(
        store, repo, {"llm_mode": "ollama", "llm_model": "test-model"},
        chunk_target_size=200, chunk_min_size=100, chunk_max_size=400,
    )
    yield store, repo, service, book_id
    repo.close()
    store.close()


def test_version_create_and_current(env):
    store, repo, service, book_id = env
    vm = VersionManager(repo, book_id)
    vid = vm.create(model_name="deepseek-chat", version_name="v1")
    assert vid > 0
    current = vm.get_current()
    assert current is not None and current["id"] == vid
    assert current["model_name"] == "deepseek-chat"
    assert current["prompt_version"] == PROMPT_VERSION
    assert current["analyzer_version"] == ANALYZER_VERSION
    assert current["status"] == "running"

    vid2 = vm.create(model_name="qwen2.5:7b")
    assert vm.get_current()["id"] == vid2, "新版本应设为当前"
    assert len(vm.list_versions()) == 2


def test_analyze_book_creates_version_and_links(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    vm = VersionManager(repo, book_id)
    versions = vm.list_versions()
    assert len(versions) == 1
    v = versions[0]
    assert v["model_name"] == "test-model"
    assert v["status"] == "done"
    assert vm.get_current()["id"] == v["id"]
    # books.current_analysis_version_id 关联
    book = store.get_book(book_id)
    assert str(book["current_analysis_version_id"]) == str(v["id"])
    # 全部 analysis_results 关联 version
    results = repo._rows(
        "SELECT DISTINCT analysis_version_id FROM analysis_results "
        "WHERE book_id = ?",
        (book_id,),
    )
    assert results == [{"analysis_version_id": v["id"]}]


def test_rerun_creates_new_version(env):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    service.analyze_book(book_id)  # 续跑也产生新版本
    vm = VersionManager(repo, book_id)
    assert len(vm.list_versions()) == 2
    assert vm.list_versions()[0]["status"] == "done"


def test_reanalyze_uses_explicit_version(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    vm = VersionManager(repo, book_id)
    v1 = vm.list_versions()[0]["id"]

    target = next(
        s for s in repo.get_dialogue_segments(book_id)
        if s["text"] == "嗯，我回来了。"
    )
    seg_id = f"ch{target['chapter_index']}:p{target['para_index']}:s{target['span_index']}"
    service.reanalyze_range(book_id, segment_ids=[seg_id], version_id=v1)
    rows = repo.get_analysis_results_by_version(book_id, v1)
    assert rows, "该版本应有分析结果"
    assert all(r["analysis_version_id"] == v1 for r in rows)


def test_compare_versions_diff(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    vm = VersionManager(repo, book_id)
    v1 = vm.list_versions()[0]["id"]

    # 第二轮：第一章全部说话人改为 李四
    gt_by_text = {g.text: g for g in GROUND_TRUTH}
    for g in GROUND_TRUTH:
        if g.chapter == "第一章 归乡":
            gt_by_text[g.text] = type("GT", (), {
                "text": g.text, "speaker": "李四", "character_id": "char_004",
            })()
    _scripted_post(monkeypatch, gt_by_text)
    service.analyze_book(book_id, force=True)
    v2 = vm.list_versions()[0]["id"]

    diff = vm.compare(v1, v2)
    assert diff, "两轮分析应存在差异"
    changes = sum(len(seg) for seg in diff.values())
    assert changes >= 5, "第一章 10 条对白中至少 5 条变化"
    # 差异须全部落在第一章：chunk_id 形如 "<book_id>:c<N>"，c<N> 所属章
    # 由该 chunk 覆盖的段落决定，这里直接核对受影响 chunk 的章节归属。
    chapter_by_chunk = {
        c.chunk_id: c.chapter_index for c in service.pipeline.build_chunks(book_id)
    }
    for chunk_id in diff:
        assert chapter_by_chunk[chunk_id] == 0, (
            f"第一章之外出现差异：{chunk_id} 属第 {chapter_by_chunk[chunk_id] + 1} 章"
        )


def test_compare_versions_no_diff(env, monkeypatch):
    store, repo, service, book_id = env
    service.analyze_book(book_id)
    vm = VersionManager(repo, book_id)
    v1 = vm.list_versions()[0]["id"]
    service.analyze_book(book_id)
    v2 = vm.list_versions()[0]["id"]
    assert vm.compare(v1, v2) == {}


def test_version_default_name(env):
    store, repo, service, book_id = env
    vm = VersionManager(repo, book_id)
    vm.create(model_name="m1")
    vm.create(model_name="m2")
    names = [v["version_name"] for v in vm.list_versions()]
    assert names == ["分析 v2", "分析 v1"]
