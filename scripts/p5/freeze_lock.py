# -*- coding: utf-8 -*-
"""生成运行依赖锁定文件（P5-01）：只锁 core + web 依赖组。

做法：从 pyproject 读出依赖根，再按 Requires-Dist 走一遍已安装环境的依赖图，
把每个包的**实际版本**写成 name==version。锁定文件是验证的输入：
scripts/p5/verify_release.py 会按它下载并安装，确认这组版本真的能跑起 Web 流程。

用法::

    python scripts/p5/freeze_lock.py --out requirements/runtime.lock.txt
    python scripts/p5/freeze_lock.py --site .venv/Lib/site-packages --site D:\\tmp\\lockenv\\Lib\\site-packages

--site 可以重复给：先在第一个目录里找，找不到再到下一个目录里找。
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from importlib.metadata import Distribution, distributions
from pathlib import Path
from typing import Iterable

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_index(sites: Iterable[Path]) -> dict[str, Distribution]:
    index: dict[str, Distribution] = {}
    for site in sites:
        if not site.is_dir():
            raise SystemExit(f"site 目录不存在：{site}")
        for dist in distributions(path=[str(site)]):
            name = dist.metadata.get("Name")
            if not name:
                continue
            key = canonicalize_name(name)
            index.setdefault(key, dist)
    return index


def roots_from_pyproject() -> list[Requirement]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)["project"]
    raw = list(project["dependencies"]) + list(
        project.get("optional-dependencies", {}).get("web", [])
    )
    return [Requirement(item) for item in raw]


def accepted(requirement: Requirement, extras: frozenset[str]) -> bool:
    marker = requirement.marker
    if marker is None:
        return True
    if marker.evaluate({"extra": ""}):
        return True
    return any(marker.evaluate({"extra": extra}) for extra in extras)


def resolve(roots: list[Requirement], index: dict[str, Distribution]) -> dict[str, str]:
    result: dict[str, str] = {}
    seen: set[tuple[str, frozenset[str]]] = set()
    queue: list[tuple[Requirement, frozenset[str]]] = [
        (root, frozenset(root.extras)) for root in roots
    ]
    while queue:
        requirement, extras = queue.pop(0)
        name = canonicalize_name(requirement.name)
        key = (name, extras)
        if key in seen:
            continue
        seen.add(key)
        dist = index.get(name)
        if dist is None:
            raise SystemExit(
                f"依赖未安装、无法锁定：{requirement.name}；"
                "请在一个可写 venv 里安装它，再用 --site 指向该 venv"
            )
        result[name] = dist.version
        for raw in dist.requires or []:
            child = Requirement(raw)
            if accepted(child, extras):
                queue.append((child, frozenset(child.extras)))
    return result


def render(resolved: dict[str, str]) -> str:
    lines = [
        "# 运行依赖锁定：core + web 依赖组（不含 desktop / dev）",
        "# 生成：python scripts/p5/freeze_lock.py --out requirements/runtime.lock.txt",
        "# 校验：python scripts/p5/verify_release.py --wheel dist/release/artifacts",
        "",
    ]
    lines.extend(f"{name}=={version}" for name, version in sorted(resolved.items()))
    return chr(10).join(lines) + chr(10)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 xMOD-AAE 运行依赖锁定文件")
    parser.add_argument("--out", default=str(REPO_ROOT / "requirements" / "runtime.lock.txt"))
    parser.add_argument(
        "--site",
        action="append",
        default=[],
        help="已安装依赖的 site-packages（可重复；缺省用当前环境）",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    sites = [Path(item) for item in args.site]
    if not sites:
        import sysconfig

        sites = [Path(sysconfig.get_paths()["purelib"])]
    index = load_index(sites)
    resolved = resolve(roots_from_pyproject(), index)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(resolved), encoding="utf-8")
    print(f"{target}：{len(resolved)} 个包")
    for name, version in sorted(resolved.items()):
        print(f"  {name}=={version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
