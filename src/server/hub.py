# -*- coding: utf-8 -*-
"""SSE 事件发布/订阅 hub（单用户，全局限流 1 会话）。

端点用 :func:`iterate_events` 产出 StreamingResponse；后台任务（播放/分析/
进度）用 :func:`publish` 广播命名事件。``publish`` 可被任意线程调用：
投递经 ``loop.call_soon_threadsafe`` 调度到订阅者所在事件循环。
每个订阅者是独立的 asyncio.Queue，慢消费只阻塞自身。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


class EventHub:
    def __init__(self, max_queue: int = 200) -> None:
        self._subscribers: dict[asyncio.Queue[dict], asyncio.AbstractEventLoop] = {}
        self._max_queue = max_queue

    def subscribe(self) -> asyncio.Queue[dict]:
        """订阅事件流（须在事件循环线程调用）。"""
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=self._max_queue)
        self._subscribers[q] = loop
        return q

    def unsubscribe(self, q: asyncio.Queue[dict]) -> None:
        self._subscribers.pop(q, None)

    def publish(self, event: str, data: Any = None) -> None:
        """线程安全广播：投递调度回订阅者所在事件循环。"""
        payload = {"event": event, "data": data}
        for q, loop in list(self._subscribers.items()):
            try:
                loop.call_soon_threadsafe(self._put, q, payload)
            except RuntimeError:
                self._subscribers.pop(q, None)

    @staticmethod
    def _put(q: asyncio.Queue[dict], payload: dict) -> None:
        # 满则丢最旧一条，保证慢客户端不阻塞广播方
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(payload)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    @asynccontextmanager
    async def stream(self) -> AsyncIterator[asyncio.Queue[dict]]:
        """订阅上下文：with 退出时自动取消订阅。"""
        q = self.subscribe()
        try:
            yield q
        finally:
            self.unsubscribe(q)


_hub: EventHub = EventHub()


def get_hub() -> EventHub:
    return _hub


def format_sse(payload: dict) -> str:
    """把 hub 载荷格式化为单条 SSE 报文（event + data）。"""
    event = payload.get("event", "message")
    data = json.dumps(payload.get("data"), ensure_ascii=False)
    return f"event: {event}\ndata: {data}\n\n"


async def iterate_events() -> AsyncIterator[str]:
    """事件流：心跳保活 + 断线后可被对端自然发现。"""
    hub = get_hub()
    async with hub.stream() as q:
        while True:
            try:
                payload = await asyncio.wait_for(q.get(), timeout=15.0)
                yield format_sse(payload)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
