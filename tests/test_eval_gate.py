# -*- coding: utf-8 -*-
"""评测门禁单测（scripts/run_eval.py 的 _evaluate_gates）。

此前 run_eval.py 只 print 指标并恒返回 0，指标退化不会让任何环节变红。
本测试锁定门禁语义：FLOOR 类须 >= 阈值、CEILING 类须 <= 阈值。
"""
import importlib.util
import os

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def run_eval():
    path = os.path.join(_REPO_ROOT, "scripts", "run_eval.py")
    spec = importlib.util.spec_from_file_location("run_eval_mod", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _perfect() -> dict:
    return {
        "speaker_accuracy": 1.0,
        "character_resolution_accuracy": 1.0,
        "dialogue_coverage": 1.0,
        "unknown_speaker_rate": 0.0,
        "unknown_character_rate": 0.0,
        "scene_accuracy": 1.0,
        "validation_failure_rate": 0.0,
    }


def test_perfect_metrics_pass(run_eval):
    assert run_eval._evaluate_gates(_perfect()) == []


def test_speaker_accuracy_below_floor_fails(run_eval):
    metrics = _perfect()
    metrics["speaker_accuracy"] = 0.90  # 下限 0.95
    failures = run_eval._evaluate_gates(metrics)
    assert len(failures) == 1
    assert "speaker_accuracy" in failures[0]


def test_dialogue_coverage_below_one_fails(run_eval):
    """覆盖率兼作分段解析回归门禁：基准小说 A 必须全覆盖。"""
    metrics = _perfect()
    metrics["dialogue_coverage"] = 0.99
    failures = run_eval._evaluate_gates(metrics)
    assert len(failures) == 1
    assert "dialogue_coverage" in failures[0]


def test_unknown_rate_above_ceiling_fails(run_eval):
    metrics = _perfect()
    metrics["unknown_speaker_rate"] = 0.25  # 上限 0.10
    failures = run_eval._evaluate_gates(metrics)
    assert len(failures) == 1
    assert "unknown_speaker_rate" in failures[0]


def test_validation_failure_rate_above_ceiling_fails(run_eval):
    metrics = _perfect()
    metrics["validation_failure_rate"] = 0.5
    failures = run_eval._evaluate_gates(metrics)
    assert len(failures) == 1
    assert "validation_failure_rate" in failures[0]


def test_multiple_failures_all_reported(run_eval):
    metrics = _perfect()
    metrics["speaker_accuracy"] = 0.1
    metrics["unknown_character_rate"] = 0.9
    failures = run_eval._evaluate_gates(metrics)
    assert len(failures) == 2


def test_missing_metric_treated_as_zero(run_eval):
    """缺指标按 0 处理：FLOOR 类判失败，不会静默跳过。"""
    failures = run_eval._evaluate_gates({})
    assert len(failures) == len(run_eval.METRIC_FLOORS)
