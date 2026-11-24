# -*- coding: utf-8 -*-
"""P4 冒烟/浏览器回归用的独立服务：固定 token + 隔离数据目录。

不碰真实用户库（P1—P4 数据边界）：数据目录用 --data-dir 显式给出，
默认落在仓库内 .tmp-p4-smoke/，可随时删除。

用法：
  .\\.venv\\Scripts\\python.exe scripts/p4/smoke_server.py --port 8766 --token p4smoke

浏览器回归（web/e2e）用同一个地址：
  PW_BASE_URL=http://127.0.0.1:8766 PW_TOKEN=p4smoke npm run test:e2e
"""
from __future__ import annotations

import argparse
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="xMOD-AAE P4 smoke server")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--token", default="p4smoke")
    parser.add_argument(
        "--data-dir",
        default=os.path.join(_REPO_ROOT, ".tmp-p4-smoke"),
    )
    args = parser.parse_args(argv)

    data_dir = os.path.abspath(args.data_dir)
    os.makedirs(data_dir, exist_ok=True)
    os.environ["XMOD_AAE_DATA_DIR"] = data_dir

    import uvicorn

    from src.server.app import create_app
    from src.server.config import ServerConfig, set_config

    cfg = ServerConfig(
        host="127.0.0.1",
        port=args.port,
        token=args.token,
        open_browser=False,
        data_dir=data_dir,
    )
    set_config(cfg)
    app = create_app(cfg)
    print(
        f"P4 smoke server: http://127.0.0.1:{args.port}/?token={args.token}  data={data_dir}",
        file=sys.stderr,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
