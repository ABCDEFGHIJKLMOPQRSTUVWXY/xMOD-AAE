# -*- coding: utf-8 -*-
"""发布候选的版本清单（P5-01）。

一个发布候选由四样东西共同定义，缺一样就不是同一个版本：

- 应用版本（xmod_aae.__version__，同时写进 wheel 元数据）；
- 契约版本与 schema 摘要（浏览器页面与 API 的对话边界）；
- 数据库迁移版本（storage.migrations.CURRENT_VERSION）；
- 前端产物（xmod_aae/web_dist，随 wheel 一起分发）。

xmod-aae --check 打印这份清单；构建脚本把它写进 release-manifest.json。
安装后用同一条命令再打印一次即可对拍，确认「页面 / 接口 / 数据库」是同一批。
"""
from __future__ import annotations

from typing import Any

from . import __version__

PACKAGE_NAME = "xmod-aae"
REQUIRES_PYTHON = ">=3.11"
MANIFEST_NAME = "release-manifest.json"


def contract_info() -> dict[str, Any]:
    """契约版本与 schema 摘要（来源：server.contracts）。"""
    from server.contracts import CONTRACT_VERSION, schema_digest

    return {"version": int(CONTRACT_VERSION), "digest": schema_digest()}


def schema_version() -> int:
    """数据库迁移目标版本（来源：storage.migrations.CURRENT_VERSION）。"""
    from storage.migrations import CURRENT_VERSION

    return int(CURRENT_VERSION)


def release_info() -> dict[str, Any]:
    """四元组：应用版本、契约版本/摘要、数据库版本、Python 要求。"""
    contract = contract_info()
    return {
        "distribution": PACKAGE_NAME,
        "version": __version__,
        "requiresPython": REQUIRES_PYTHON,
        "contractVersion": contract["version"],
        "contractDigest": contract["digest"],
        "schemaVersion": schema_version(),
    }
