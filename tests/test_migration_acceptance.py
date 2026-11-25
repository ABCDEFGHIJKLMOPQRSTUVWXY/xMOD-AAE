# -*- coding: utf-8 -*-
"""P5-03：迁移副本演练的回归测试（对应 scripts/p5/migrate_acceptance.py）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_script():
    path = REPO_ROOT / "scripts" / "p5" / "migrate_acceptance.py"
    spec = importlib.util.spec_from_file_location("migrate_acceptance", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_v1_multibook_scenario(tmp_path):
    script = _load_script()
    result = script.normal_run("v1", tmp_path)
    assert result["ok"], [c for c in result["checks"] if not c["ok"]]
    assert result["version"] == 11
    assert len(result["revisions"]) == 3
    by_book = {item["book_id"]: item for item in result["revisions"]}
    assert by_book["b-book"]["source_hash"] is None
    assert by_book["b-book"]["source_hash_verified"] == 0
    assert by_book["a-book"]["source_hash_verified"] == 1


def test_v7_duplicates_scenario(tmp_path):
    script = _load_script()
    result = script.normal_run("v7", tmp_path)
    assert result["ok"], [c for c in result["checks"] if not c["ok"]]
    assert result["version"] == 11
    unmapped = result["unmapped"]
    assert len(unmapped["segments"]) == 1
    assert unmapped["segments"][0]["reason"] == "no_speaker"
    assert len(unmapped["pending"]) == 1


def test_fault_matrix_is_reentrant(tmp_path):
    script = _load_script()
    v1 = script.fault_matrix("v1", tmp_path)
    v7 = script.fault_matrix("v7", tmp_path)
    assert v1["total"] == 11 and v1["failures"] == 0, v1["runs"]
    assert v7["total"] == 4 and v7["failures"] == 0, v7["runs"]
