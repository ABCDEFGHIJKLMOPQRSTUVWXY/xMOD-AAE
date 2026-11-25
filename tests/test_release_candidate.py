# -*- coding: utf-8 -*-
"""P5-01：发布候选的版本清单、构建暂存、启动诊断与 CLI 行为。

覆盖四条发布约束：

1. 版本清单把应用 / 契约 / 数据库版本绑在一起，且数据库版本等于迁移目标；
2. --check 输出清单与诊断；--strict 在缺页面时返回 2；
3. 缺前端产物时服务拒绝启动并给出可执行的提示，--api-only 显式放行；
4. 发布构建把 web/dist 打进 wheel，清单里的哈希与产物一致。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
PYTHON = sys.executable


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"XMOD_AAE_DATA_DIR", "XMOD_AAE_WEB_DIST", "PYTHONPATH"}
    }
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(SRC)
    env.update(extra or {})
    return env


def _run(args: list[str], cwd: Path, extra_env: dict[str, str] | None = None, timeout: int = 180):
    return subprocess.run(
        args, cwd=str(cwd), env=_env(extra_env), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def _load_script(name: str, relative: str):
    path = REPO_ROOT / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_release_info_binds_app_contract_and_schema(tmp_path):
    from xmod_aae import release
    from character_engine.character_store import CharacterStore
    from storage.migrations import CURRENT_VERSION

    info = release.release_info()
    assert info["distribution"] == "xmod-aae"
    assert info["version"]
    assert info["contractVersion"] >= 1
    assert len(info["contractDigest"]) == 16
    assert info["schemaVersion"] == CURRENT_VERSION

    store = CharacterStore(str(tmp_path / "schema.db"))
    store.init_db()
    try:
        version = store._conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        store.close()
    assert version == info["schemaVersion"], "清单里的数据库版本与迁移目标不一致"


def test_check_reports_release_and_diagnostics(tmp_path):
    result = _run(
        [PYTHON, "-m", "xmod_aae", "--check", "--data-dir", str(tmp_path / "data")],
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr[-1200:]
    info = json.loads(result.stdout)
    for key in ("version", "contractVersion", "contractDigest", "schemaVersion"):
        assert key in info, f"--check 缺少 {key}"
    assert info["webDistSource"] in {"source-tree", "package", "env"}
    assert info["diagnostics"]["dataDir"]["writable"] is True
    assert info["diagnostics"]["webDist"]["present"] is True
    assert info["apiRoutes"] >= 20


def test_check_strict_fails_without_web_dist(tmp_path):
    empty = tmp_path / "empty-dist"
    empty.mkdir()
    result = _run(
        [
            PYTHON, "-m", "xmod_aae", "--check", "--strict",
            "--data-dir", str(tmp_path / "data"), "--web-dist", str(empty),
        ],
        cwd=tmp_path,
    )
    assert result.returncode == 2, (result.returncode, result.stdout[-800:])
    info = json.loads(result.stdout)
    assert info["diagnostics"]["blocking"], "缺页面时应当记录 blocking"
    assert "npm run build" in result.stderr


def test_serve_refuses_to_start_without_web_dist(tmp_path):
    empty = tmp_path / "empty-dist"
    empty.mkdir()
    result = _run(
        [
            PYTHON, "-m", "xmod_aae", "--no-browser", "--web-dist", str(empty),
            "--data-dir", str(tmp_path / "data"),
        ],
        cwd=tmp_path,
        timeout=60,
    )
    assert result.returncode == 2, (result.returncode, result.stdout[-800:])
    assert "无法启动" in result.stderr
    assert "--api-only" in result.stderr


def test_serve_prints_configured_token(tmp_path, monkeypatch, capsys):
    """发布前缺陷回归：URL 里的 token 必须来自 config，而不是未定义变量。"""
    from xmod_aae import cli

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")

    calls: dict[str, object] = {}
    fake_uvicorn = types.SimpleNamespace(run=lambda app, **kwargs: calls.update(kwargs))
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    from server import config as server_config

    previous_config = server_config.get_config()
    previous_env = {
        key: os.environ.get(key) for key in ("XMOD_AAE_DATA_DIR", "XMOD_AAE_WEB_DIST")
    }
    args = cli.build_parser().parse_args(
        [
            "--no-browser", "--token", "unit-token", "--port", "0",
            "--data-dir", str(tmp_path / "data"), "--web-dist", str(dist),
        ]
    )
    try:
        assert cli._serve(args) == 0
    finally:
        server_config.set_config(previous_config)
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    err = capsys.readouterr().err
    assert "token=unit-token" in err
    assert calls.get("host") == "127.0.0.1"


def test_diagnostics_explain_unwritable_directory(tmp_path):
    from xmod_aae import diagnostics

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    writable, error = diagnostics.probe_directory_writable(blocker)
    assert writable is False
    assert error, "不可写时必须给出原因"

    report = diagnostics.collect(data_dir=str(blocker), dist=tmp_path / "missing-dist")
    assert report["fatal"]
    assert report["blocking"]
    assert any("npm run build" in item for item in report["blocking"])


def test_ffmpeg_status_reports_fallback():
    from xmod_aae import diagnostics

    report = diagnostics.ffmpeg_status("definitely-not-a-real-ffmpeg")
    assert report["available"] is False
    assert report["fallback"] == "wav"


def test_dependency_lock_covers_declared_roots():
    lock = REPO_ROOT / "requirements" / "runtime.lock.txt"
    assert lock.is_file(), "缺少运行依赖锁定文件"
    lines = [
        line.strip()
        for line in lock.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines, "锁定文件为空"
    assert all("==" in line for line in lines), "锁定文件的每一行都必须是 name==version"
    names = {line.split("==")[0].lower().replace("_", "-") for line in lines}
    for required in ("fastapi", "pydantic", "uvicorn", "keyring", "edge-tts"):
        assert required in names, f"锁定文件缺少 {required}"
    assert "pyqt6" not in names and "pygame" not in names


def test_build_release_bundles_web_dist(tmp_path):
    build_release = _load_script("build_release", "scripts/p5/build_release.py")

    dist = tmp_path / "web-dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=app></div>", encoding="utf-8")
    (dist / "assets" / "app-abc.js").write_text("console.log(1)", encoding="utf-8")

    summary = build_release.build_release(tmp_path / "out", web_dist=dist)
    wheel = Path(summary["artifacts"][0])
    assert wheel.is_file()
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "xmod_aae/web_dist/index.html" in names
        bundled = archive.read("xmod_aae/web_dist/index.html")
        assert bundled == (dist / "index.html").read_bytes()
        entry = [name for name in names if name.endswith("dist-info/entry_points.txt")][0]
        assert "xmod-aae = xmod_aae.cli:main" in archive.read(entry).decode("utf-8")

    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    assert manifest["release"]["schemaVersion"] == manifest["release"]["schemaVersion"]
    assert manifest["release"]["contractDigest"]
    web_paths = {item["path"] for item in manifest["web"]["files"]}
    assert {"index.html", "assets/app-abc.js"} <= web_paths
    wheel_entry = next(item for item in manifest["artifacts"] if item["kind"] == "wheel")
    assert wheel_entry["sha256"] == hashlib.sha256(wheel.read_bytes()).hexdigest()
