# -*- coding: utf-8 -*-
"""命令行入口（P3-02 / P5-01）：xmod-aae、python -m xmod_aae。

三种行为：

- --check：打印版本清单（应用/契约/数据库）与启动诊断后退出，不绑定端口；
- --check --strict：同上，但「数据目录不可写」「前端产物缺失」返回退出码 2；
- 缺省：起本地 FastAPI 服务（随机空闲端口 + 一次性 token，可选自动开浏览器）。

发布形态默认要求前端产物存在：缺页面时拒绝启动并给出构建命令，--api-only 可
显式放行纯 API 调试。旧入口 src/server/run.py 只把参数转发到这里。
"""
from __future__ import annotations

import argparse
import json
import secrets
import socket
import sys
import threading
import time
import webbrowser
from urllib.request import Request, urlopen

from . import __version__, diagnostics, paths, release
from .factory import configure_environment, create_app, describe_environment


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _probe_ready(url: str, token: str, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            request = Request(url, headers={"X-Auth-Token": token})
            with urlopen(request, timeout=1.0) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - 端口未就绪时的任何失败都等价
            time.sleep(0.25)
    return False


def _health_url(url: str) -> str:
    """访问地址 → 健康检查地址（去掉查询串与末尾斜杠）。

    ``url`` 形如 ``http://127.0.0.1:5173/?token=...``；直接拼 ``/api/health`` 会得到
    ``http://127.0.0.1:5173//api/health``（双斜杠，服务端 404），就绪探测永远
    失败、浏览器也就永远不会自动打开。
    """
    return f"{url.split('?')[0].rstrip('/')}/api/health"


def _open_browser_soon(url: str, token: str) -> None:
    def _waiter() -> None:
        if _probe_ready(_health_url(url), token):
            webbrowser.open(url)

    threading.Thread(target=_waiter, daemon=True).start()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xmod-aae",
        description="xMOD-AAE 本地服务（Vue Web + 本地 FastAPI）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（缺省仅本机）")
    parser.add_argument("--port", type=int, default=0, help="端口（0=自动选择空闲端口）")
    parser.add_argument("--token", default="", help="一次性访问 token（缺省随机生成）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument(
        "--data-dir",
        default="",
        help="数据根目录（books/cache/store.db/secrets.json；缺省 APPDATA/xMOD-AAE）",
    )
    parser.add_argument(
        "--web-dist", default="", help="前端构建产物目录（缺省按包内/源码树顺序解析）"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="自检：打印版本清单与启动诊断后退出，不启动服务",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="配合 --check：数据目录不可写或前端产物缺失时返回退出码 2",
    )
    parser.add_argument(
        "--api-only",
        action="store_true",
        help="显式允许无前端产物启动（只提供 /api，用于调试）",
    )
    parser.add_argument(
        "--version", action="version", version=f"xmod-aae {__version__}"
    )
    return parser


def _check(args: argparse.Namespace) -> int:
    """不启动服务：证明能导入核心、能建应用，并暴露版本与路径解析结果。"""
    configure_environment(args.data_dir or None, args.web_dist or None)

    info = describe_environment()
    info.update(release.release_info())
    report = diagnostics.collect(
        data_dir=info["dataDir"], dist=args.web_dist or None
    )
    info["diagnostics"] = report

    from server.contracts.registry import iter_app_api_routes

    app = create_app()
    info["apiRoutes"] = len(iter_app_api_routes(app))
    print(json.dumps(info, ensure_ascii=False, indent=2))

    if args.strict and (report["fatal"] or report["blocking"]):
        for message in report["fatal"] + report["blocking"]:
            print(f"自检失败：{message}", file=sys.stderr)
        return 2
    return 0


def build_config(args: argparse.Namespace):
    """构造服务配置：默认只监听本机 + 随机一次性 token（本地鉴权是默认行为）。"""
    from server.config import ServerConfig

    return ServerConfig(
        host=args.host,
        port=args.port or _pick_free_port(),
        token=args.token or secrets.token_urlsafe(32),
        open_browser=not args.no_browser,
    )


def _serve(args: argparse.Namespace) -> int:
    configure_environment(args.data_dir or None, args.web_dist or None)

    from config import get_app_data_dir

    report = diagnostics.collect(
        data_dir=get_app_data_dir(), dist=args.web_dist or None
    )
    if report["fatal"]:
        for message in report["fatal"]:
            print(f"无法启动：{message}", file=sys.stderr)
        return 2
    if report["blocking"] and not args.api_only:
        for message in report["blocking"]:
            print(f"无法启动：{message}", file=sys.stderr)
        return 2
    if args.api_only and report["blocking"]:
        print("以纯 API 模式启动：不托管前端页面（--api-only）。", file=sys.stderr)
    for message in report["warnings"]:
        print(f"注意：{message}", file=sys.stderr)

    from server.config import set_config

    config = build_config(args)
    set_config(config)
    app = create_app(config)

    url = f"http://{config.host}:{config.port}/?token={config.token}"
    print(f"服务已启动：{url}", file=sys.stderr)
    if config.open_browser:
        _open_browser_soon(url, config.token)

    import uvicorn  # web 依赖组：只在真正起服务时导入

    uvicorn.run(app, host=config.host, port=config.port, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.check:
            return _check(args)
        return _serve(args)
    except OSError as exc:
        location = exc.filename or "数据目录"
        print(
            f"启动失败：{location}：{diagnostics.describe_os_error(exc)}",
            file=sys.stderr,
        )
        return 2
