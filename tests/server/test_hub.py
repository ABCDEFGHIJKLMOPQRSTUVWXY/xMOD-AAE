# -*- coding: utf-8 -*-
"""SSE hub 线程安全发布：publish 可从任意线程调度到订阅者事件循环。"""
import asyncio
import threading

from src.server.hub import EventHub, format_sse


def test_publish_from_worker_thread_delivers_to_async_reader():
    hub = EventHub()

    async def run():
        async with hub.stream() as sub:
            # 模拟 preload/分析线程 publish（不经事件循环）
            t = threading.Thread(
                target=lambda: hub.publish("play", {"index": 3})
            )
            t.start()
            t.join()
            payload = await asyncio.wait_for(sub.get(), timeout=2.0)
            return payload

    payload = asyncio.run(run())
    assert payload["event"] == "play"
    assert payload["data"] == {"index": 3}


def test_format_sse():
    msg = format_sse({"event": "state_changed", "data": {"playing": True}})
    assert msg.startswith("event: state_changed\n")
    assert 'data: {"playing": true}' in msg
    assert msg.endswith("\n\n")
