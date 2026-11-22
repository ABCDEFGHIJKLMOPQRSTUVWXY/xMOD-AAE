# -*- coding: utf-8 -*-
"""开发期后端：固定 127.0.0.1:8765 起 src/server（配合 Vite dev proxy）。

用法（仓库根目录，venv python）::

    python scripts/dev_server.py [--reload]
"""
import argparse
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="xMOD-AAE dev server")
    parser.add_argument("--reload", action="store_true", help="uvicorn 热重载")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    import uvicorn

    if args.reload:
        # reload 需要 import 字符串 + 工厂函数，每次重载重建 app
        uvicorn.run(
            "src.server.app:create_dev_app", host="127.0.0.1",
            port=args.port, reload=True, log_level="info",
        )
        return

    from src.server.app import create_dev_app

    app = create_dev_app()
    print(f"开发后端：http://127.0.0.1:{args.port}/  (Vite dev 见 web/)", file=sys.stderr)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
