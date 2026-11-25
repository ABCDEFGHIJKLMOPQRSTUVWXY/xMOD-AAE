# -*- coding: utf-8 -*-
"""验证发布候选（P5-01）：干净 venv -> 真安装 -> 自检 -> 起服务对拍。

验证的是「装出来的东西」，不是源码树：

1. 新建空 venv（不继承仓库路径、不设 PYTHONPATH）；
2. 用 pip 安装 wheel 及其依赖（默认走配置的索引；--offline 时改用本机
   site-packages 复制依赖闭包，供断网环境复核）；
3. 从无关目录执行 xmod-aae --check，确认 repoRoot 为 None、页面来自包内；
4. 用 console script 起服务，抓首页/静态资源/健康/契约，与 wheel 内页面逐字节对拍；
5. 结果写 verify-report.json，任何一项失败返回 1。

用法::

    python scripts/p5/verify_release.py --wheel dist/release/artifacts
    python scripts/p5/verify_release.py --wheel dist/release/artifacts --offline
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT = "xmod-aae"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def venv_python(venv: Path) -> Path:
    candidate = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not candidate.is_file():
        raise SystemExit(f"venv 里没有解释器：{candidate}")
    return candidate


def site_packages(venv: Path) -> Path:
    if os.name == "nt":
        return venv / "Lib" / "site-packages"
    parts = sorted((venv / "lib").glob("python3*"))
    if not parts:
        raise SystemExit("找不到 venv 的 site-packages")
    return parts[0] / "site-packages"


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE"}
    }
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_DEFAULT_TIMEOUT"] = "20"
    env["PIP_RETRIES"] = "2"
    env.update(extra or {})
    return env


def run(args: list[str], *, cwd: Path, env: dict[str, str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def wheel_requirements(wheel: Path) -> list[str]:
    """从 wheel 的 METADATA 读 Requires-Dist（验证的是产物，不是 pyproject）。"""
    with zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if not names:
            raise SystemExit("wheel 里没有 METADATA")
        metadata = archive.read(names[0]).decode("utf-8")
    prefix = "Requires-Dist:"
    return [line[len(prefix):].strip() for line in metadata.splitlines() if line.startswith(prefix)]


def dependency_closure(roots: Iterable[tuple[str, frozenset[str]]]) -> list[str]:
    """按 Requires-Dist 走一遍安装图，只取当前环境成立的边（--offline 用）。"""
    from importlib.metadata import PackageNotFoundError, distribution
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    result: list[str] = []
    seen: set[tuple[str, frozenset[str]]] = set()
    queue: list[tuple[str, frozenset[str]]] = [
        (canonicalize_name(name), frozenset(wanted)) for name, wanted in roots
    ]
    while queue:
        name, wanted = queue.pop(0)
        key = (name, wanted)
        if key in seen:
            continue
        seen.add(key)
        try:
            dist = distribution(name)
        except PackageNotFoundError as exc:
            raise SystemExit(f"依赖图中缺少已安装的包：{name}（换 --online 或在有网环境解析）") from exc
        if name not in result:
            result.append(name)
        for raw in dist.requires or []:
            requirement = Requirement(raw)
            marker = requirement.marker
            accepted = marker is None or marker.evaluate({"extra": ""})
            if not accepted:
                for extra in wanted:
                    if marker is not None and marker.evaluate({"extra": extra}):
                        accepted = True
                        break
            if not accepted:
                continue
            queue.append((canonicalize_name(requirement.name), frozenset(requirement.extras)))
    return result


def copy_distribution(name: str, target_root: Path) -> int:
    """按 RECORD 复制一个已安装分发包（不复制字节码缓存）。"""
    from importlib.metadata import distribution

    dist = distribution(name)
    count = 0
    for item in dist.files or []:
        relative = Path(str(item))
        if relative.is_absolute() or ".." in relative.parts:
            continue
        if relative.suffix in {".pyc", ".pyo"} or "__pycache__" in relative.parts:
            continue
        source = Path(dist.locate_file(item))
        if not source.is_file():
            continue
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        count += 1
    return count


def install_offline(vpy: Path, wheel: Path, v_site: Path, env: dict[str, str], out: Path) -> dict[str, Any]:
    """断网模式：只装 wheel，依赖从本机 site-packages 复制。"""
    installed = run(
        [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--no-index", "--no-deps",
         "--disable-pip-version-check", "--force-reinstall", str(wheel)],
        cwd=out, env=env, timeout=300,
    )
    from packaging.requirements import Requirement

    roots: list[tuple[str, frozenset[str]]] = []
    for raw in wheel_requirements(wheel):
        requirement = Requirement(raw)
        marker = requirement.marker
        accepted = marker is None or marker.evaluate({"extra": ""})
        if not accepted:
            accepted = any(marker.evaluate({"extra": extra}) for extra in ("web",))
        if accepted:
            roots.append((requirement.name, frozenset(requirement.extras)))
    copied: dict[str, int] = {}
    for name in dependency_closure(roots):
        if name.replace("-", "_") in {"xmod_aae", "xmod_aae_web"}:
            continue
        copied[name] = copy_distribution(name, v_site)
    return {
        "mode": "offline-copy",
        "ok": installed.returncode == 0,
        "log": (installed.stdout + installed.stderr)[-1500:],
        "packages": copied,
    }


def lock_requirements(lock: Path) -> list[str]:
    lines = []
    for raw in lock.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def install_from_lock(
    vpy: Path, wheel: Path, env: dict[str, str], out: Path, lock: Path
) -> dict[str, Any]:
    """按锁定文件逐个安装（--no-deps 固定版本），最后装 wheel 本体。

    逐个安装而不是一次 -r：单个包的请求很小，也不会触发解析回溯；
    每个包的结果都记录下来，失败时能直接指出是哪一个。
    """
    results: list[dict[str, Any]] = []
    ok = True
    requirements = lock_requirements(lock)
    for index, requirement in enumerate(requirements, start=1):
        print(f"  [{index}/{len(requirements)}] {requirement}", flush=True)
        proc = run(
            [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--no-deps",
             "--disable-pip-version-check", "--timeout", "15", "--retries", "1",
             "--progress-bar", "off", requirement],
            cwd=out, env=env, timeout=180,
        )
        results.append({
            "requirement": requirement,
            "ok": proc.returncode == 0,
            "tail": (proc.stdout + proc.stderr)[-500:],
        })
        if proc.returncode != 0:
            ok = False
            break

    install_wheel = run(
        [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--no-deps",
         "--force-reinstall", "--disable-pip-version-check", "--progress-bar", "off",
         str(wheel)],
        cwd=out, env=env, timeout=300,
    )
    listing = run([str(vpy), "-m", "pip", "list", "--format=json"], cwd=out, env=env, timeout=120)
    packages: list[str] = []
    try:
        packages = [item["name"] for item in json.loads(listing.stdout)]
    except (json.JSONDecodeError, KeyError, TypeError):
        packages = []
    return {
        "mode": "lock-per-package",
        "ok": ok and install_wheel.returncode == 0,
        "results": results,
        "wheelInstall": (install_wheel.stdout + install_wheel.stderr)[-800:],
        "packages": packages,
    }


def http_get(url: str, token: str = "", timeout: float = 10.0) -> tuple[int, bytes, dict[str, str]]:
    headers = {"X-Auth-Token": token} if token else {}
    headers["X-Contract-Version"] = "1"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def wait_health(base: str, token: str, timeout: float = 45.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status, _body, _headers = http_get(f"{base}/api/health", token, timeout=2.0)
            if status == 200:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)
    return False


def verify(
    wheel: Path,
    out: Path,
    *,
    offline: bool = False,
    deps_from: Path | None = None,
    python: str = sys.executable,
    extras: str = "web",
    lock_path: Path | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    wheel = wheel.resolve()
    out = out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    venv = out / "venv"
    data = out / "data"
    cwd = out / "cwd"
    cwd.mkdir()

    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: Any = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    env = clean_env()
    print("[verify] 创建 venv ...", flush=True)
    created = run([python, "-m", "venv", str(venv)], cwd=out, env=env, timeout=180)
    record("venv 创建", created.returncode == 0, created.stderr[-800:])

    vpy = venv_python(venv)
    v_site = site_packages(venv)

    print("[verify] 安装 wheel 与依赖 ...", flush=True)
    lock = Path(lock_path or REPO_ROOT / "requirements" / "runtime.lock.txt").expanduser().resolve()
    if offline:
        deps_from = Path(deps_from) if deps_from else REPO_ROOT / ".venv" / "Lib" / "site-packages"
        install = install_offline(vpy, wheel, v_site, env, out)
    else:
        deps_from = None
        if not lock.is_file():
            raise SystemExit(f"锁定文件不存在：{lock}")
        install = install_from_lock(vpy, wheel, env, out, lock)
    detail = install.get("log") or install.get("wheelInstall") or ""
    record("wheel 安装", install["ok"], str(detail)[-1500:])
    package_count = len(install["packages"])
    record("运行依赖已安装", package_count > 5, f"{package_count} 个（{install['mode']}）")

    missing_ui = run(
        [str(vpy), "-c", "import importlib.util as u; print([m for m in ('PyQt6','pygame') if u.find_spec(m)])"],
        cwd=cwd, env=env, timeout=timeout,
    )
    record("未安装 Qt/pygame", missing_ui.stdout.strip() == "[]", missing_ui.stdout.strip())

    print("[verify] 执行 --check ...", flush=True)
    check_run = run(
        [str(vpy), "-m", "xmod_aae", "--check", "--strict", "--data-dir", str(data)],
        cwd=cwd, env=env, timeout=timeout,
    )
    payload: dict[str, Any] = {}
    try:
        payload = json.loads(check_run.stdout)
    except json.JSONDecodeError:
        payload = {}
    record("--check 退出码", check_run.returncode == 0, check_run.stderr[-800:])
    record("--check 输出可解析", bool(payload), check_run.stdout[:200])
    record("安装形态不识别源码树", payload.get("repoRoot") is None, payload.get("repoRoot"))
    record("页面来自包内", payload.get("webDistSource") == "package", payload.get("webDistSource"))
    record("数据库版本在清单里", isinstance(payload.get("schemaVersion"), int), payload.get("schemaVersion"))

    with zipfile.ZipFile(wheel) as archive:
        bundled = archive.read("xmod_aae/web_dist/index.html")
    record("wheel 内页面存在", bool(bundled), sha256_bytes(bundled)[:16])

    script = venv / ("Scripts/xmod-aae.exe" if os.name == "nt" else "bin/xmod-aae")
    version_run = run([str(script), "--version"], cwd=cwd, env=env, timeout=timeout)
    record("console script 可执行", version_run.returncode == 0, version_run.stdout.strip())

    print("[verify] 启动服务并抓页面 ...", flush=True)
    port = free_port()
    token = "verify-" + sha256_bytes(str(time.time()).encode())[:16]
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [str(script), "--no-browser", "--port", str(port), "--token", token, "--data-dir", str(data)],
        cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    http: dict[str, Any] = {}
    try:
        ready = wait_health(base, token, timeout=45)
        record("服务就绪", ready, f"{base}/api/health")
        if ready:
            status, body, _headers = http_get(f"{base}/", token)
            http["indexStatus"] = status
            http["indexSha256"] = sha256_bytes(body)
            http["indexBytes"] = len(body)
            record("首页 200", status == 200, status)
            record("首页与 wheel 内页面一致", sha256_bytes(body) == sha256_bytes(bundled), http["indexSha256"][:16])

            html = body.decode("utf-8", "replace")
            asset = ""
            position = html.find("/assets/")
            if position >= 0:
                end = html.find('"', position)
                if end > position:
                    asset = html[position:end]
            if asset:
                status, asset_body, _headers = http_get(f"{base}{asset}", token)
                http["asset"] = {"path": asset, "status": status, "bytes": len(asset_body)}
                record("静态资源 200", status == 200, asset)
                asset_file = v_site / "xmod_aae" / "web_dist" / asset.lstrip("/")
                record("静态资源与包内文件一致",
                       asset_file.is_file() and sha256_file(asset_file) == sha256_bytes(asset_body),
                       asset)
            else:
                record("静态资源引用存在", False, "首页里没找到 /assets/ 引用")

            status, contract_body, _headers = http_get(f"{base}/api/contract", token)
            contract: dict[str, Any] = {}
            try:
                contract = json.loads(contract_body)
            except json.JSONDecodeError:
                contract = {}
            http["contractStatus"] = status
            http["contract"] = contract
            record("契约接口 200", status == 200, status)
            record("契约版本与清单一致",
                   contract.get("version") == payload.get("contractVersion"),
                   f"{contract.get('version')} vs {payload.get('contractVersion')}")
            record("契约摘要与清单一致",
                   contract.get("schemaDigest") == payload.get("contractDigest"),
                   contract.get("schemaDigest"))

            status, _books, _headers = http_get(f"{base}/api/books", token)
            http["booksStatus"] = status
            record("鉴权接口 200", status == 200, status)
            status, _no_token, _headers = http_get(f"{base}/api/books")
            record("无 token 被拒", status == 401, status)
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        http["serverLog"] = (process.stdout.read() if process.stdout else "")[-1200:]

    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "wheel": str(wheel),
        "wheelSha256": sha256_file(wheel),
        "venv": str(venv),
        "install": install,
        "lock": None if offline else str(lock),
        "lockSha256": None if offline else sha256_file(lock),
        "depsFrom": str(deps_from) if deps_from else None,
        "checks": checks,
        "checkPayload": payload,
        "http": http,
        "ok": all(item["ok"] for item in checks),
    }
    (out / "verify-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="验证 xMOD-AAE 发布候选")
    parser.add_argument("--wheel", required=True, help="wheel 路径（或含 wheel 的目录）")
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "verify"))
    parser.add_argument("--offline", action="store_true", help="断网：依赖从本机 site-packages 复制")
    parser.add_argument("--deps-from", default="")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--extras", default="web")
    parser.add_argument("--lock", default=str(REPO_ROOT / "requirements" / "runtime.lock.txt"))
    args = parser.parse_args(list(argv) if argv is not None else None)

    wheel = Path(args.wheel)
    if wheel.is_dir():
        wheels = sorted(wheel.glob("*.whl"))
        if not wheels:
            raise SystemExit(f"目录里没有 wheel：{wheel}")
        wheel = wheels[-1]

    report = verify(
        wheel,
        Path(args.out),
        offline=args.offline,
        deps_from=Path(args.deps_from) if args.deps_from else None,
        python=args.python,
        extras=args.extras,
        lock_path=Path(args.lock),
    )
    failed = [item for item in report["checks"] if not item["ok"]]
    print(json.dumps(
        {
            "ok": report["ok"],
            "wheel": report["wheel"],
            "report": str(Path(args.out).resolve() / "verify-report.json"),
            "failed": failed,
        },
        ensure_ascii=False, indent=2,
    ))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
