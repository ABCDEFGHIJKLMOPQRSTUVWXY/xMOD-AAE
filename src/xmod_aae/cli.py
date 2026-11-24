# -*- coding: utf-8 -*-
"""命令行入口（P3-02）：``xmod-aae`` / ``python -m xmod_aae``。

子命令只有两个行为差异：

- ``--check``：打印数据目录、静态资源、契约版本与 /api 路由数后退出，不绑定端口；
- 缺省：起本地 FastAPI 服务（随机空闲端口 + 一次性 token，可选自动开浏览器）。

旧入口 ``src/server/run.py`` 只把参数转发到这里，不再自己拼装。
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

from . import __version__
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


def _open_browser_soon(url: str, token: str) -> None:
    def _waiter() -> None:
        if _probe_ready(f"{url.split('?')[0]}/api/health", token):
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
        help="自检：打印环境与契约信息后退出，不启动服务",
    )
    parser.add_argument(
        "--version", action="version", version=f"xmod-aae {__version__}"
    )
    return parser


def _check(args: argparse.Namespace) -> int:
    """不启动服务：证明「能导入核心、能建应用」，并暴露路径解析结果。"""
    configure_environment(args.data_dir or None, args.web_dist or None)

    info = describe_environment()
    from server.contracts import CONTRACT_VERSION, schema_digest

    from server.contracts.registry import iter_app_api_routes

    app = create_app()
    info["contractVersion"] = CONTRACT_VERSION
    info["contractDigest"] = schema_digest()
    info["apiRoutes"] = len(iter_app_api_routes(app))
    print(json.dumps(info, ensure_ascii=False, indent=2))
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

    from server.config import set_config

    config = build_config(args)
    set_config(config)
    port = config.port
    app = create_app(config)

    url = f"http://{args.host}:{port}/?token={token}"
    print(f"服务已启动：{url}", file=sys.stderr)
    if config.open_browser:
        _open_browser_soon(url, token)

    import uvicorn  # web 依赖组：只在真正起服务时导入

    uvicorn.run(app, host=config.host, port=config.port, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        return _check(args)
    return _serve(args)
