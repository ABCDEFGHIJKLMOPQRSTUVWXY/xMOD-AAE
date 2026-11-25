# -*- coding: utf-8 -*-
"""生成发布候选（P5-01）：暂存树 -> wheel/sdist -> 版本清单。

为什么先「暂存」再构建：

- 前端产物 web/dist 是构建物（不进 git），必须被拷进 wheel 的 xmod_aae/web_dist，
  否则安装后只有 API、没有页面；
- 构建过程会在项目根写 egg-info/build，暂存树把它们关在输出目录里，源码树保持干净；
- 发布候选要能和无网络的验证脚本一起用：构建本身不需要联网。

用法（仓库根目录，venv python）::

    python scripts/p5/build_release.py              # 用已有 web/dist
    python scripts/p5/build_release.py --web-build   # 先跑 npm run build
    python scripts/p5/build_release.py --out D:\tmp\release
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
WEB = REPO_ROOT / "web"
MANIFEST_NAME = "release-manifest.json"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.egg-info", "web_dist")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def files_below(root: Path) -> list[dict[str, Any]]:
    """相对路径 + sha256 + 字节数，按路径排序。"""
    items: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        items.append(
            {
                "path": path.relative_to(root).as_posix(),
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
        )
    return items


def git_state(repo: Path) -> dict[str, Any]:
    def _run(args: list[str]) -> str | None:
        try:
            result = subprocess.run(
                args, cwd=str(repo), capture_output=True, text=True, timeout=30
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    commit = _run(["git", "rev-parse", "HEAD"])
    status = _run(["git", "status", "--porcelain"])
    return {"commit": commit, "dirty": None if status is None else bool(status)}


def check_web_contract(repo: Path, contract_version: int) -> None:
    """页面构建输入里的契约版本必须等于服务端版本。"""
    generated = repo / "web" / "src" / "api" / "contract.gen.ts"
    if not generated.is_file():
        raise SystemExit(
            f"缺少前端契约文件：{generated}；先运行 python scripts/gen_web_contract.py"
        )
    match = re.search(r"CONTRACT_VERSION\s*=\s*(\d+)", generated.read_text(encoding="utf-8"))
    if match is None:
        raise SystemExit(f"无法从 {generated} 解析 CONTRACT_VERSION")
    page_version = int(match.group(1))
    if page_version != contract_version:
        raise SystemExit(
            "前端页面与服务端契约版本不一致："
            f"page={page_version} server={contract_version}；"
            "先运行 python scripts/gen_web_contract.py 并重建 web/dist"
        )


def stage_project(out: Path, web_dist: Path) -> Path:
    """把构建输入摊平成暂存树（pyproject + README + src + 打包后的页面）。"""
    stage = out / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    for name in ("pyproject.toml", "README.md"):
        source = REPO_ROOT / name
        if not source.is_file():
            raise SystemExit(f"暂存缺少必需文件：{source}")
        shutil.copy2(source, stage / name)

    shutil.copytree(SRC, stage / "src", ignore=IGNORE)
    index = web_dist / "index.html"
    if not index.is_file():
        raise SystemExit(
            f"前端产物不存在：{index}；先在 web/ 运行 npm run build，"
            "或用 --web-dist 指向已构建目录"
        )
    shutil.copytree(web_dist, stage / "src" / "xmod_aae" / "web_dist")
    return stage


def build_artifacts(stage: Path, out: Path) -> list[Path]:
    """用 setuptools 的 PEP 517 后端就地构建 wheel 与 sdist（不联网）。"""
    from setuptools import build_meta

    artifacts = out / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd()
    os.chdir(stage)
    try:
        wheel_name = build_meta.build_wheel(str(artifacts))
        sdist_name = build_meta.build_sdist(str(artifacts))
    finally:
        os.chdir(previous)
    return [artifacts / wheel_name, artifacts / sdist_name]


def inspect_wheel(wheel: Path, web_dist: Path) -> dict[str, Any]:
    """wheel 里必须有可启动的入口和页面；页面字节和构建输入一致。"""
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        required = [
            "xmod_aae/cli.py",
            "xmod_aae/release.py",
            "xmod_aae/diagnostics.py",
            "xmod_aae/web_dist/index.html",
            "server/app.py",
            "config.py",
        ]
        missing = [name for name in required if name not in names]
        if missing:
            raise SystemExit(f"wheel 缺少必需文件：{missing}")
        entry = [name for name in names if name.endswith(".dist-info/entry_points.txt")]
        if not entry:
            raise SystemExit("wheel 缺少 entry_points.txt")
        entry_text = archive.read(entry[0]).decode("utf-8")
        if "xmod-aae = xmod_aae.cli:main" not in entry_text:
            raise SystemExit(f"wheel 的 console script 不正确：{entry_text!r}")
        bundled_index = archive.read("xmod_aae/web_dist/index.html")
    digest = hashlib.sha256(bundled_index).hexdigest()
    expected = sha256_file(web_dist / "index.html")
    if digest != expected:
        raise SystemExit(
            "wheel 内的 index.html 与 web/dist 不一致："
            f"{digest} != {expected}"
        )
    return {"files": len(names), "indexSha256": digest}


def read_project_metadata() -> dict[str, Any]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        data = tomllib.load(handle)
    project = data["project"]
    return {
        "name": project["name"],
        "version": project["version"],
        "requiresPython": project["requires-python"],
        "dependencies": project["dependencies"],
        "extras": project.get("optional-dependencies", {}),
    }


def release_metadata() -> dict[str, Any]:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    from xmod_aae import release

    return release.release_info()


def write_manifest(
    out: Path,
    *,
    web_dist: Path,
    artifacts: list[Path],
    wheel_info: dict[str, Any],
    metadata: dict[str, Any],
    release: dict[str, Any],
    git: dict[str, Any],
) -> Path:
    manifest = {
        "manifestVersion": 1,
        "builtAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git": git,
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
        },
        "project": metadata,
        "release": release,
        "web": {
            "source": str(web_dist),
            "indexSha256": wheel_info["indexSha256"],
            "files": files_below(web_dist),
        },
        "artifacts": [
            {
                "file": path.name,
                "kind": "wheel" if path.suffix == ".whl" else "sdist",
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
            for path in artifacts
        ],
    }
    target = out / MANIFEST_NAME
    target.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


def build_release(
    out: Path,
    *,
    web_dist: Path | None = None,
    web_build: bool = False,
    npm: str | None = None,
) -> dict[str, Any]:
    """构建并返回摘要（供 CLI 与测试复用）。"""
    out = Path(out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    web_dist = (
        Path(web_dist).expanduser().resolve() if web_dist is not None else WEB / "dist"
    )

    if web_build:
        executable = npm or shutil.which("npm")
        if not executable:
            raise SystemExit("找不到 npm：无法重建前端；改传 --web-dist 或先手工构建")
        subprocess.run(
            [executable, "run", "build"], cwd=str(WEB), check=True
        )

    release = release_metadata()
    check_web_contract(REPO_ROOT, int(release["contractVersion"]))

    stage = stage_project(out, web_dist)
    artifacts = build_artifacts(stage, out)
    wheel = next(path for path in artifacts if path.suffix == ".whl")
    wheel_info = inspect_wheel(wheel, web_dist)
    metadata = read_project_metadata()
    manifest = write_manifest(
        out,
        web_dist=web_dist,
        artifacts=artifacts,
        wheel_info=wheel_info,
        metadata=metadata,
        release=release,
        git=git_state(REPO_ROOT),
    )
    return {
        "out": str(out),
        "stage": str(stage),
        "artifacts": [str(path) for path in artifacts],
        "manifest": str(manifest),
        "release": release,
        "wheel": wheel_info,
    }


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 xMOD-AAE 发布候选")
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "release"))
    parser.add_argument("--web-dist", default="")
    parser.add_argument("--web-build", action="store_true", help="构建前先跑 npm run build")
    args = parser.parse_args(list(argv) if argv is not None else None)

    summary = build_release(
        Path(args.out),
        web_dist=Path(args.web_dist) if args.web_dist else None,
        web_build=args.web_build,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
