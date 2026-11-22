# -*- coding: utf-8 -*-
"""Web 版服务端入口：``python -m src.server.run``。

- 启动前把 repo 根与 ``src/`` 注入 sys.path（旧式顶层 import）；
- 随机可用端口 + 生成一次性 token（未显式指定时）；
- 就绪后（探测 /api/health）自动打开默认浏览器。

参数：``--port``、``--no-browser``、``--token``。
"""
from __future__ import annotations

import argparse
import secrets
import socket
import sys
import threading
import time
import webbrowser
from urllib.request import Request, urlopen

from .bootstrap import ensure_paths

ensure_paths()

import uvicorn  # noqa: E402


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _probe_ready(url: str, token: str, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            req = Request(url, headers={"X-Auth-Token": token})
            with urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def _open_browser_soon(url: str, token: str) -> None:
    def _waiter():
        if _probe_ready(f"{url}/api/health", token):
            webbrowser.open(url)

    threading.Thread(target=_waiter, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="xMOD-AAE server")
    parser.add_argument("--port", type=int, default=0, help="端口（0=自动选择）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--token", default="", help="一次性访问 token（缺省自动生成）")
    args = parser.parse_args(argv)

    from .app import create_app
    from .config import ServerConfig, set_config

    port = args.port or _pick_free_port()
    token = args.token or secrets.token_urlsafe(32)
    cfg = ServerConfig(host="127.0.0.1", port=port, token=token,
                       open_browser=not args.no_browser)
    set_config(cfg)
    app = create_app(cfg)

    url = f"http://127.0.0.1:{port}/?token={token}"
    if cfg.open_browser:
        _open_browser_soon(url, token)
    else:
        print(f"服务已启动：{url}", file=sys.stderr)

    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
