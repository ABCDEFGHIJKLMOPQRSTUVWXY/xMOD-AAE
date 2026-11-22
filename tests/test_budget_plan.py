# -*- coding: utf-8 -*-
"""P2-04：请求预算、计划指纹与预算/用量留档。

硬约束：
- 必要上下文与正文放不进预算时明确失败，不清空上下文凑数；
- 输出预留真的从可用额度里扣掉；
- 模型/提示词/切块/预算任一变化 → 新计划指纹与新 chunk_plan_id；
- 估算 token 与实测 token 分开记录，实测缺失就留空，不伪造。
"""
from __future__ import annotations

import json

import pytest

from analysis_pipeline import budget


def _config(**overrides) -> dict:
    base = dict(
        model="gpt-4o-mini",
        prompt_version="speaker-v1.0",
        analyzer_version="0.1",
        chunk_target_size=5000,
        chunk_min_size=3000,
        chunk_max_size=6500,
        overlap_size=500,
        budget_tokens=12000,
        output_reserve_tokens=1200,
        token_per_char=1.0,
        active_character_limit=20,
    )
    base.update(overrides)
    return budget.plan_config(**base)


def test_plan_request_splits_available_budget():
    plan = budget.plan_request(
        total_tokens=1000,
        output_reserve_tokens=200,
        body_tokens=300,
        necessary_tokens=100,
        token_per_char=1.0,
    )
    assert plan.available_tokens == 800
    assert plan.elastic_tokens == 400
    assert (plan.previous_tokens, plan.next_tokens, plan.memory_tokens) == (200, 100, 100)
    assert plan.estimated_prompt_tokens == 800
    assert plan.chars(200) == 200


def test_output_reserve_reduces_available_budget():
    with pytest.raises(budget.BudgetError):
        budget.plan_request(
            total_tokens=100,
            output_reserve_tokens=100,
            body_tokens=1,
            necessary_tokens=0,
        )


def test_body_over_budget_raises_with_actionable_message():
    with pytest.raises(budget.BudgetError) as excinfo:
        budget.plan_request(
            total_tokens=800,
            output_reserve_tokens=200,
            body_tokens=700,
            necessary_tokens=50,
        )
    message = str(excinfo.value)
    assert "请求超出预算" in message
    assert "不要清空上下文凑数" in message


def test_assert_request_fits_accepts_plan_and_dict():
    plan = budget.plan_request(
        total_tokens=1000,
        output_reserve_tokens=0,
        body_tokens=500,
        necessary_tokens=100,
    )
    budget.assert_request_fits(plan, 0)
    budget.assert_request_fits(plan.as_dict(), 399)
    with pytest.raises(budget.BudgetError):
        budget.assert_request_fits(plan, 401)
    with pytest.raises(budget.BudgetError):
        budget.assert_request_fits(plan.as_dict(), 401)


@pytest.mark.parametrize(
    "overrides",
    [
        {"model": "another-model"},
        {"prompt_version": "speaker-v1.1"},
        {"analyzer_version": "0.2"},
        {"chunk_target_size": 4000},
        {"chunk_max_size": 7000},
        {"overlap_size": 600},
        {"budget_tokens": 16000},
        {"output_reserve_tokens": 800},
        {"token_per_char": 0.9},
        {"active_character_limit": 12},
    ],
)
def test_plan_fingerprint_changes_with_any_plan_input(overrides):
    baseline = budget.plan_fingerprint(_config())
    assert budget.plan_fingerprint(_config()) == baseline
    assert budget.plan_fingerprint(_config(**overrides)) != baseline


@pytest.fixture()
def repo_env(tmp_path):
    from character_engine.character_store import CharacterStore
    from storage import identity
    from storage.repository import AnalysisRepository

    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    store.add_book("b-plan", "计划书", str(tmp_path / "missing.txt"))
    repo = AnalysisRepository(db_path)
    with repo.transaction():
        identity.register_legacy_identity(repo._connect(), "b-plan")
    revision_id = repo.get_book_identity("b-plan")["current_revision_id"]
    yield repo, revision_id
    repo.close()
    store.close()


def test_chunk_plan_registration_is_idempotent_and_config_sensitive(repo_env):
    repo, revision_id = repo_env
    config = _config()

    first = repo.ensure_chunk_plan("b-plan", revision_id, config)
    assert first["created"] is True
    second = repo.ensure_chunk_plan("b-plan", revision_id, config)
    assert second["created"] is False
    assert second["chunk_plan_id"] == first["chunk_plan_id"]

    changed = repo.ensure_chunk_plan("b-plan", revision_id, _config(model="another-model"))
    assert changed["chunk_plan_id"] != first["chunk_plan_id"]

    plans = repo._rows(
        "SELECT * FROM chunk_plans WHERE book_id = ? AND planner_version = ?",
        ("b-plan", budget.PLANNER_VERSION),
    )
    assert len(plans) == 2, "legacy 冻结计划之外，两份新计划分别对应两份配置"
    stored = repo.get_chunk_plan(changed["chunk_plan_id"])
    assert json.loads(stored["config_json"])["model"] == "another-model"
    assert stored["planner_version"] == budget.PLANNER_VERSION


def test_attempt_records_estimated_and_actual_tokens_separately(repo_env):
    repo, revision_id = repo_env
    plan = repo.ensure_chunk_plan("b-plan", revision_id, _config())
    metadata = {
        "budget": {"estimated_prompt_tokens": 4321, "total_tokens": 12000},
        "estimated_prompt_tokens": 4321,
        "actual_usage": {"prompt_tokens": 4000, "completion_tokens": 321},
        "attempts": 2,
        "plan_fingerprint": "abc123",
    }
    attempt_id = repo.create_attempt(
        "b-plan",
        revision_id,
        plan["chunk_plan_id"],
        "b-plan:c0",
        verdict="ok",
        candidate_json="{}",
        budget_json=json.dumps(metadata, ensure_ascii=False),
    )
    row = repo.get_attempt(attempt_id)
    stored = json.loads(row["budget_json"])
    assert stored["estimated_prompt_tokens"] == 4321
    assert stored["actual_usage"]["prompt_tokens"] == 4000
    assert stored["actual_usage"]["prompt_tokens"] != stored["estimated_prompt_tokens"]
    assert stored["attempts"] == 2


def test_attempt_without_actual_usage_does_not_invent_numbers(repo_env):
    repo, revision_id = repo_env
    plan = repo.ensure_chunk_plan("b-plan", revision_id, _config())
    attempt_id = repo.create_attempt(
        "b-plan",
        revision_id,
        plan["chunk_plan_id"],
        "b-plan:c1",
        verdict="failed",
        budget_json=json.dumps({"actual_usage": None}),
    )
    stored = json.loads(repo.get_attempt(attempt_id)["budget_json"])
    assert stored["actual_usage"] is None
