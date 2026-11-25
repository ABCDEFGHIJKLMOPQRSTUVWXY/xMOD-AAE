# -*- coding: utf-8 -*-
"""P5-02：无 Qt 安装验证（删除 Qt 之前的门槛，不删除任何代码）。

在独立 venv 里只装「正式 core + web 依赖 + pytest」，不装 PyQt6/pygame，然后：

1. 确认 pip 列表里没有 PyQt6/pygame；
2. 往 venv 写入 sitecustomize.py，让任何进程一旦 import PyQt6/pygame 立即失败
   （不只是「没装」，而是「装了也不许用」）；
3. 跑完整 pytest（Qt 专属测试用 importorskip 跳过，其余全部执行）；
4. 检查应用导入链：create_app() 之后 sys.modules 不应出现 ui/player/PyQt6/pygame；
5. 用 console script 起服务，走 HTTP 生产流程：首页/静态资源/健康/契约/导入/章节/删除；
6. 结果写 no-qt-report.json。

用法::

    python scripts/p5/verify_no_qt.py --wheel dist/release/artifacts --out dist/no-qt
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_release import (  # noqa: E402
    clean_env,
    free_port,
    run,
    sha256_bytes,
    sha256_file,
    site_packages,
    venv_python,
)

BLOCKER = '''# P5-02 无 Qt 验证：任何 import PyQt6/pygame 都失败（不只是没装）。
import importlib.abc
import sys

_BLOCKED = {"PyQt6", "pygame"}


class _NoQtFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in _BLOCKED:
            raise ModuleNotFoundError(
                "No module named " + repr(fullname) + " (no-qt verification)",
                name=fullname,
            )
        return None


sys.meta_path.insert(0, _NoQtFinder())
'''


def install_lock(vpy: Path, out: Path, lock: Path, env: dict[str, str]) -> dict[str, Any]:
    requirements = [
        line.strip()
        for line in lock.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    results = []
    for index, requirement in enumerate(requirements, start=1):
        print(f"  [{index}/{len(requirements)}] {requirement}", flush=True)
        proc = run(
            [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--no-deps",
             "--disable-pip-version-check", "--timeout", "15", "--retries", "1",
             "--progress-bar", "off", requirement],
            cwd=out, env=env, timeout=240,
        )
        results.append({"requirement": requirement, "ok": proc.returncode == 0})
        if proc.returncode != 0:
            return {"ok": False, "results": results, "tail": (proc.stdout + proc.stderr)[-1200:]}
    return {"ok": True, "results": results}


def pip_list(vpy: Path, env: dict[str, str], cwd: Path) -> list[str]:
    listing = run([str(vpy), "-m", "pip", "list", "--format=json"], cwd=cwd, env=env, timeout=120)
    try:
        return [item["name"] for item in json.loads(listing.stdout)]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []


def parse_pytest_summary(text: str) -> dict[str, Any]:
    """取 pytest 最后一行汇总（如 '608 passed, 2 skipped in 217s'）。"""
    import re

    summary = {"passed": 0, "skipped": 0, "failed": 0, "errors": 0, "line": ""}
    for line in reversed(text.splitlines()):
        if re.search(r"\d+ (passed|failed|skipped|error)", line):
            summary["line"] = line.strip().strip("=").strip()
            break
    for key, word in (("passed", "passed"), ("skipped", "skipped"), ("failed", "failed"), ("errors", "error")):
        match = re.search(r"(\d+) " + word + r"\b", summary["line"])
        if match:
            summary[key] = int(match.group(1))
    return summary


CONTRACT_VERSION = "1"  # /api/contract 报的版本；业务端点缺头会被 409


def http_json(base: str, token: str, path: str) -> tuple[int, Any]:
    request = urllib.request.Request(
        f"{base}{path}",
        headers={"X-Auth-Token": token, "X-Contract-Version": CONTRACT_VERSION},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def http_upload(base: str, token: str, path: str, file_path: Path) -> tuple[int, Any]:
    boundary = "----xmod-aa-b0undary"
    data = file_path.read_bytes()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    request = urllib.request.Request(
        f"{base}{path}",
        data=body,
        method="POST",
        headers={
            "X-Auth-Token": token,
            "X-Contract-Version": CONTRACT_VERSION,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def http_delete(base: str, token: str, path: str) -> int:
    request = urllib.request.Request(
        f"{base}{path}",
        method="DELETE",
        headers={"X-Auth-Token": token, "X-Contract-Version": CONTRACT_VERSION},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def verify(
    *,
    out: Path,
    wheel: Path,
    lock: Path,
    python: str = sys.executable,
    pytest_version: str = "9.1.1",
    timeout: int = 900,
    venv_dir: Path | None = None,
) -> dict[str, Any]:
    out = Path(out).expanduser().resolve()
    wheel = Path(wheel).expanduser().resolve()
    lock = Path(lock).expanduser().resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    # 工作区目录带 Low 完整性标签，里面新建的 python.exe 会以 Low 运行，
    # 连 %TEMP% 都写不了（SQLite 临时文件因此报 unable to open database file）。
    # 所以 venv 默认放到系统临时目录（Medium），产物与报告仍留在 out。
    venv = Path(venv_dir).resolve() if venv_dir else Path(
        tempfile.mkdtemp(prefix="xmod-aae-noqt-venv-")
    )
    data = out / "data"
    cwd = out / "cwd"
    cwd.mkdir()
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, detail: Any = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    env = clean_env()
    print("[no-qt] 创建 venv ...", flush=True)
    created = run([python, "-m", "venv", str(venv)], cwd=out, env=env, timeout=180)
    record("venv 创建", created.returncode == 0, created.stderr[-500:])

    vpy = venv_python(venv)
    v_site = site_packages(venv)

    print("[no-qt] 安装锁定运行依赖 ...", flush=True)
    install = install_lock(vpy, out, lock, env)
    record("运行依赖安装（按锁）", install["ok"], install.get("tail", ""))

    print("[no-qt] 安装 wheel 与 pytest ...", flush=True)
    wheel_install = run(
        [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--no-deps",
         "--force-reinstall", "--disable-pip-version-check", "--progress-bar", "off", str(wheel)],
        cwd=out, env=env, timeout=300,
    )
    record("wheel 安装", wheel_install.returncode == 0, (wheel_install.stdout + wheel_install.stderr)[-800:])
    # pytest 跑测试；wheel/setuptools 供 test_release_candidate 在进程内构建 wheel。
    pytest_install = run(
        [str(vpy), "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
         "--progress-bar", "off", f"pytest=={pytest_version}", "wheel", "setuptools>=68"],
        cwd=out, env=env, timeout=300,
    )
    record("pytest 安装", pytest_install.returncode == 0, (pytest_install.stdout + pytest_install.stderr)[-500:])

    packages = pip_list(vpy, env, cwd)
    lowered = {name.lower().replace("_", "-") for name in packages}
    record("pip 列表无 PyQt6", "pyqt6" not in lowered, sorted(lowered & {"pyqt6", "pyqt6-qt6", "pyqt6-sip"}))
    record("pip 列表无 pygame", "pygame" not in lowered, "pygame" in lowered)
    record("运行依赖已安装", len(packages) >= 40, len(packages))

    (v_site / "sitecustomize.py").write_text(BLOCKER, encoding="utf-8")
    blocked = run(
        [str(vpy), "-c", "import pygame"],
        cwd=cwd, env=env, timeout=60,
    )
    record("sitecustomize 阻断 pygame", blocked.returncode != 0, (blocked.stderr or "").strip().splitlines()[-1:] or "")
    blocked_qt = run(
        [str(vpy), "-c", "import PyQt6"],
        cwd=cwd, env=env, timeout=60,
    )
    record("sitecustomize 阻断 PyQt6", blocked_qt.returncode != 0, (blocked_qt.stderr or "").strip().splitlines()[-1:] or "")

    print("[no-qt] 运行完整 pytest ...", flush=True)
    test_env = dict(env)
    test_env["PYTHONDONTWRITEBYTECODE"] = "1"
    tests = subprocess.run(
        [str(vpy), "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=str(REPO_ROOT), env=test_env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    summary = parse_pytest_summary((tests.stdout or "") + (tests.stderr or ""))
    record(
        "pytest 全部通过",
        tests.returncode == 0 and summary["failed"] == 0 and summary["errors"] == 0,
        summary["line"],
    )

    print("[no-qt] 检查导入链 ...", flush=True)
    probe = (
        "import json, sys, time\n"
        "from xmod_aae.factory import create_app\n"
        "app = create_app()\n"
        "time.sleep(0.1)\n"
        "bad = sorted({name.split('.')[0] for name in sys.modules} & {'PyQt6', 'pygame', 'ui', 'player'})\n"
        "print(json.dumps({'bad': bad}))\n"
    )
    graph = run(
        [str(vpy), "-c", probe],
        cwd=cwd, env={**env, "XMOD_AAE_DATA_DIR": str(data)}, timeout=120,
    )
    graph_payload = {}
    try:
        graph_payload = json.loads(graph.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        graph_payload = {}
    record("导入链不含桌面模块", graph.returncode == 0 and graph_payload.get("bad") == [], graph_payload)

    print("[no-qt] 启动服务并走生产流程 ...", flush=True)
    check = run(
        [str(vpy), "-m", "xmod_aae", "--check", "--strict", "--data-dir", str(data)],
        cwd=cwd, env=env, timeout=120,
    )
    check_payload = {}
    try:
        check_payload = json.loads(check.stdout)
    except json.JSONDecodeError:
        check_payload = {}
    record("--check 通过", check.returncode == 0, check.stderr[-500:])
    record("安装形态页面来自包内", check_payload.get("webDistSource") == "package", check_payload.get("webDistSource"))

    port = free_port()
    token = "noqt-" + sha256_bytes(str(time.time()).encode())[:12]
    base = f"http://127.0.0.1:{port}"
    script = venv / ("Scripts/xmod-aae.exe" if os.name == "nt" else "bin/xmod-aae")
    sample = REPO_ROOT / "web" / "e2e" / "fixtures" / "sample_book.txt"
    process = subprocess.Popen(
        [str(script), "--no-browser", "--port", str(port), "--token", token, "--data-dir", str(data)],
        cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    flow: dict[str, Any] = {"base": base, "sample": str(sample)}
    try:
        deadline = time.monotonic() + 45
        ready = False
        while time.monotonic() < deadline:
            try:
                status, _ = http_json(base, token, "/api/health")
                if status == 200:
                    ready = True
                    break
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.3)
        record("服务就绪", ready, "")

        if ready:
            index_request = urllib.request.Request(f"{base}/")
            with urllib.request.urlopen(index_request, timeout=10) as response:
                index_body = response.read()
            flow["indexStatus"] = 200
            flow["indexBytes"] = len(index_body)
            with zipfile.ZipFile(wheel) as archive:
                bundled = archive.read("xmod_aae/web_dist/index.html")
            record("首页 200 且等于包内页面", sha256_bytes(index_body) == sha256_bytes(bundled), flow["indexBytes"])

            status, contract = http_json(base, token, "/api/contract")
            flow["contract"] = contract
            record("契约接口 200", status == 200, contract)

            status, books = http_json(base, token, "/api/books")
            record("书架接口 200", status == 200, len(books or []))
            imported = None
            if sample.is_file():
                status, imported = http_upload(base, token, "/api/books/import", sample)
                flow["import"] = {"status": status, "book": (imported or {}).get("id")}
                record("导入书籍成功", status == 200 and bool(imported), status)
            else:
                record("导入书籍成功", False, f"样例不存在：{sample}")

            if imported:
                book_id = imported["id"]
                status, chapters = http_json(base, token, f"/api/books/{book_id}/chapters")
                flow["chapters"] = {"status": status, "count": len((chapters or {}).get("chapters", []))}
                record("章节列表非空", status == 200 and flow["chapters"]["count"] > 0, flow["chapters"])
                status, view = http_json(base, token, f"/api/books/{book_id}/chapters/0")
                paragraphs = (view or {}).get("paragraphs") or (view or {}).get("blocks") or []
                flow["chapterView"] = {"status": status, "paragraphs": len(paragraphs)}
                record("章节视图可取", status == 200 and len(paragraphs) > 0, flow["chapterView"])
                status, listed = http_json(base, token, "/api/books")
                record("书架包含新书", any(item.get("id") == book_id for item in (listed or [])), len(listed or []))
                flow["deleteStatus"] = http_delete(base, token, f"/api/books/{book_id}")
                record("删除书籍 200", flow["deleteStatus"] == 200, flow["deleteStatus"])

            no_token = urllib.request.Request(
                f"{base}/api/books",
                headers={"X-Contract-Version": CONTRACT_VERSION},
            )
            try:
                with urllib.request.urlopen(no_token, timeout=5) as response:
                    flow["noToken"] = response.status
            except urllib.error.HTTPError as exc:
                flow["noToken"] = exc.code
            record("无 token 被拒", flow["noToken"] == 401, flow["noToken"])
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
        flow["serverLog"] = ((process.stdout.read() if process.stdout else "") or "")[-1200:]

    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "wheel": str(wheel),
        "wheelSha256": sha256_file(wheel),
        "venv": str(venv),
        "lock": str(lock),
        "packages": packages,
        "install": install,
        "pytest": {**summary, "returncode": tests.returncode, "tail": ((tests.stdout or "") + (tests.stderr or ""))[-1500:]},
        "importGraph": graph_payload,
        "flow": flow,
        "checks": checks,
        "ok": all(item["ok"] for item in checks),
    }
    (out / "no-qt-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-02 无 Qt 安装验证")
    parser.add_argument("--wheel", default=str(REPO_ROOT / "dist" / "release" / "artifacts"))
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "no-qt"))
    parser.add_argument("--lock", default=str(REPO_ROOT / "requirements" / "runtime.lock.txt"))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--pytest-version", default="9.1.1")
    parser.add_argument("--venv-dir", default="", help="venv 位置（缺省：系统临时目录）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    wheel = Path(args.wheel)
    if wheel.is_dir():
        wheels = sorted(wheel.glob("*.whl"))
        if not wheels:
            raise SystemExit(f"目录里没有 wheel：{wheel}")
        wheel = wheels[-1]

    report = verify(
        out=Path(args.out),
        wheel=wheel,
        lock=Path(args.lock),
        python=args.python,
        pytest_version=args.pytest_version,
        venv_dir=Path(args.venv_dir) if args.venv_dir else None,
    )
    failed = [item for item in report["checks"] if not item["ok"]]
    print(json.dumps(
        {
            "ok": report["ok"],
            "report": str(Path(args.out).resolve() / "no-qt-report.json"),
            "pytest": report["pytest"]["line"],
            "failed": failed,
        },
        ensure_ascii=False, indent=2,
    ))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
