# -*- coding: utf-8 -*-
"""契约版本与协商（P3-01）。

版本语义：`CONTRACT_VERSION` 是一个**单调递增的整数**，只表达「线上字段集
是否兼容」。只增字段不改语义 → 不升版本；删字段/改语义/改事件载荷 → 升版本
并由服务端拒绝旧客户端。

协商通道（客户端自报）：
- HTTP：请求头 `X-Contract-Version`；
- SSE：查询参数 `contract`（EventSource 不能带自定义请求头）。

缺省（不带）视为 **legacy 客户端**：`LEGACY_CLIENTS_ALLOWED` 为 True 时放行，
这就是旧 Qt/旧 Web 构建的过渡窗口；P5-06 删除旧入口后置 False，缺省即拒绝。
"""
from __future__ import annotations

CONTRACT_VERSION = 1
CONTRACT_HEADER = "X-Contract-Version"
CONTRACT_QUERY_PARAM = "contract"
CONTRACT_PATH = "/api/contract"
LEGACY_CLIENTS_ALLOWED = True


def parse_client_version(raw: str | None) -> int | None:
    """把客户端自报版本解析为整数；缺省返回 None，格式非法返回 -1。"""
    if raw is None or not str(raw).strip():
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return -1


def is_compatible(raw: str | None) -> bool:
    """客户端版本是否可与当前服务端对话（缺省按 legacy 策略）。"""
    version = parse_client_version(raw)
    if version is None:
        return LEGACY_CLIENTS_ALLOWED
    return version == CONTRACT_VERSION
