# -*- coding: utf-8 -*-
"""P3-02：正式包、CLI 与依赖边界。

四条硬要求，逐条对应测试：

1. **不装 PyQt6/pygame** 也能导入核心、创建应用、访问 ``/api/health`；
2. **安装布局**（把 ``src/`` 当作 site-packages 的形态）下不依赖仓库相对位置，
   可从任意 cwd 启动；
3. **旧入口**（``python -m src.server.run``）仍可用，参数由新 CLI 统一；
4. **打包元数据**：console script、基础依赖不含 UI、可选依赖组齐全，
   ``packages.find.include` 覆盖 ``src/`` 下每个真实包。

关于「打包」的边界：本机受限模式下 ``pip install --target`` 要起构建后端子进程
（管道被拦），本轮不做真实 wheel 构建，因此第 2 条用**等价布局**（把 ``src/`` 整体
复制成 site 目录）验证导入与路径解析；第 4 条静态检查 pyproject 元数据。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import tomllib

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")

# 阻断 UI 依赖：任何一次 import 都会抛错，把「不装 Qt 也能跑核心」变成可执行断言。
_BLOCKER = textwrap.dedent(
    """
    import importlib.abc
    import sys

    BLOCKED = {"PyQt6", "pygame"}

    class _Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in BLOCKED:
                raise ImportError("boundary test blocked: " + fullname)
            return None

    sys.meta_path.insert(0, _Blocker())
    """
)


def _run(args, *, cwd, env_extra=None, timeout=180):
    env = {**os.environ, **(env_extra or {})}
    env.pop("PYTHONPATH", None)
    env.update(env_extra or {})
    return subprocess.run(
        args, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout
    )


def _python_args(*args):
    return [sys.executable, *args]


def test_core_app_works_without_qt_or_pygame(tmp_path):
    script = _BLOCKER + textwrap.dedent(
        """
        import json
        import sys

        from fastapi.testclient import TestClient
        from xmod_aae.factory import create_app

        app = create_app()
        client = TestClient(app)
        response = client.get("/api/health")
        loaded = sorted({name.split(".")[0] for name in sys.modules} & {"PyQt6", "pygame"})
        print(json.dumps({"status": response.status_code, "body": response.json(),
                          "loaded": loaded}))
        """
    )
    result = _run(
        _python_args("-c", script),
        cwd=tmp_path,
        env_extra={"PYTHONPATH": SRC_DIR, "XMOD_AAE_DATA_DIR": str(tmp_path / "data")},
    )
    assert result.returncode == 0, result.stderr[-1500:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["status"] == 200
    assert payload["body"]["status"] == "ok"
    assert payload["loaded"] == [], f"核心路径意外导入了 UI 依赖：{payload['loaded']}"


def test_package_import_is_lazy(tmp_path):
    """``import xmod_aae`` 只拿版本号：不导入 fastapi / server / uvicorn / UI。"""
    script = textwrap.dedent(
        """
        import json
        import sys
        import xmod_aae

        heavy = sorted(
            name for name in sys.modules
            if name.split(".")[0] in {"fastapi", "server", "uvicorn", "PyQt6", "pygame"}
        )
        print(json.dumps({"version": xmod_aae.__version__, "heavy": heavy}))
        """
    )
    result = _run(
        _python_args("-c", script),
        cwd=tmp_path,
        env_extra={"PYTHONPATH": SRC_DIR, "XMOD_AAE_DATA_DIR": str(tmp_path / "data")},
    )
    assert result.returncode == 0, result.stderr[-1500:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["version"]
    assert payload["heavy"] == [], f"包入口导入了重依赖：{payload['heavy']}"


def test_cli_check_from_arbitrary_cwd(tmp_path):
    workdir = tmp_path / "elsewhere"
    workdir.mkdir()
    result = _run(
        _python_args("-m", "xmod_aae", "--check", "--data-dir", str(tmp_path / "data")),
        cwd=workdir,
        env_extra={"PYTHONPATH": SRC_DIR},
    )
    assert result.returncode == 0, result.stderr[-1500:]
    info = json.loads(result.stdout)
    assert info["package"] == "xmod_aae"
    assert info["dataDir"] == str(tmp_path / "data")
    assert info["apiRoutes"] >= 20, f"/api 路由未统计到：{info['apiRoutes']}"
    assert info["contractVersion"] >= 1
    # 源码树形态：静态资源解析到仓库 web/dist，而不是 cwd
    assert info["webDist"].replace("\\", "/").endswith("/web/dist")


@pytest.fixture(scope="module")
def staged_site(tmp_path_factory):
    """把 ``src/`` 复制成 site-packages 形态（不写 .venv、不联网、不起构建后端）。"""
    stage = tmp_path_factory.mktemp("stage")
    site = stage / "site"
    shutil.copytree(
        SRC_DIR, site, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    )
    return stage, site


def test_staged_layout_contains_entrypoints(staged_site):
    _stage, site = staged_site
    assert (site / "xmod_aae" / "__main__.py").is_file()
    assert (site / "xmod_aae" / "cli.py").is_file()
    assert (site / "server" / "app.py").is_file()
    assert (site / "storage" / "repository.py").is_file()
    assert (site / "config.py").is_file()


def test_staged_layout_runs_from_any_cwd(staged_site, tmp_path):
    stage, site = staged_site
    workdir = tmp_path / "run-elsewhere"
    workdir.mkdir()
    result = _run(
        _python_args("-m", "xmod_aae", "--check", "--data-dir", str(tmp_path / "data2")),
        cwd=workdir,
        env_extra={"PYTHONPATH": str(site)},
    )
    assert result.returncode == 0, result.stderr[-1500:]
    info = json.loads(result.stdout)
    assert info["repoRoot"] is None, "安装形态不应识别出源码树"
    normalized = info["webDist"].replace("\\", "/")
    assert normalized.startswith(str(site).replace("\\", "/")), (
        f"静态资源没有走包内位置：{info['webDist']}"
    )
    assert info["apiRoutes"] >= 20


def test_pyproject_declares_package_boundary():
    with open(os.path.join(REPO_ROOT, "pyproject.toml"), "rb") as handle:
        config = tomllib.load(handle)

    project = config["project"]
    assert project["requires-python"].startswith(">=3.11")
    assert project["scripts"]["xmod-aae"] == "xmod_aae.cli:main"

    base = " ".join(project["dependencies"]).lower()
    for forbidden in ("pyqt6", "pygame"):
        assert forbidden not in base, f"{forbidden} 不能出现在基础依赖里"

    extras = project["optional-dependencies"]
    assert set(extras) >= {"web", "desktop", "dev"}
    assert "uvicorn" in " ".join(extras["web"]).lower()
    assert "pyqt6" in " ".join(extras["desktop"]).lower()

    setuptools_cfg = config["tool"]["setuptools"]
    assert setuptools_cfg["package-dir"][""] == "src"
    assert set(setuptools_cfg["py-modules"]) == {"config", "secret_store"}

    includes = setuptools_cfg["packages"]["find"]["include"]
    actual = {
        name
        for name in os.listdir(SRC_DIR)
        if os.path.isdir(os.path.join(SRC_DIR, name))
        and name != "__pycache__"
        and os.path.isfile(os.path.join(SRC_DIR, name, "__init__.py"))
    }
    packed = {pattern.rstrip("*") for pattern in includes}
    missing = {
        name for name in actual if not any(name == pattern or name.startswith(pattern) for pattern in packed)
    }
    assert not missing, f"这些包不会被装进 wheel：{sorted(missing)}"


def test_legacy_entry_delegates_to_cli():
    result = _run(
        _python_args("-m", "src.server.run", "--help"),
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert "--data-dir" in result.stdout, "旧入口没有转发到新 CLI"
    assert "--check" in result.stdout
