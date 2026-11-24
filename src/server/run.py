# -*- coding: utf-8 -*-
"""旧入口适配（P3-02 起）：``python -m src.server.run`` → :func:`xmod_aae.cli.main`。

参数（``--port``、``--no-browser``、``--token``）由新 CLI 全量兼容，并额外支持
``--data-dir``、``--web-dist``、``--check``。保留本模块只为过渡期脚本与文档不失效；
正式入口是 ``python -m xmod_aae``（安装后是 ``xmod-aae``）。
"""
from __future__ import annotations

from .bootstrap import ensure_paths


def main(argv: list[str] | None = None) -> int:
    ensure_paths()
    from xmod_aae.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
