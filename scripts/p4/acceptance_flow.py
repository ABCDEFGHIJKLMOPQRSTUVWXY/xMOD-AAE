# -*- coding: utf-8 -*-
"""P4-08 脚本化验收（HTTP 级）：E03 取消/继续与任务状态语义。

与 Playwright 浏览器验收分开：这里证明服务端状态机与 Web 端看到的字段一致，
不替代真实浏览器结果。运行前先启动 scripts/p4/acceptance_server.py。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _wait(client, predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get('/api/analysis/status').json()
        if predicate(last):
            return last
        time.sleep(0.15)
    raise SystemExit(f'状态未达到预期: {last}')


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="P4 HTTP acceptance")
    parser.add_argument("--base", default="http://127.0.0.1:8767")
    parser.add_argument("--token", default="p4accept")
    args = parser.parse_args(argv)

    import httpx

    client = httpx.Client(
        base_url=args.base,
        timeout=10.0,
        headers={'X-Auth-Token': args.token, 'X-Client-Id': 'acceptance-cli'},
    )

    books = client.get('/api/books').json()
    book = next((item for item in books if item['title'] == 'sample_book'), None)
    if book is None:
        sample = os.path.join(_REPO, 'web', 'e2e', 'fixtures', 'sample_book.txt')
        with open(sample, 'rb') as handle:
            response = client.post(
                '/api/books/import',
                files={'file': ('sample_book.txt', handle, 'text/plain')},
            )
        response.raise_for_status()
        book = response.json()

    started = client.post('/api/analysis/start', json={'bookId': book['id']})
    started.raise_for_status()
    running = _wait(client, lambda status: status.get('phase') == 'running')

    cancel = client.post('/api/analysis/cancel')
    cancel.raise_for_status()
    cancelling = _wait(
        client,
        lambda status: status.get('phase') in ('cancelling', 'cancelled'),
    )
    cancelled = _wait(client, lambda status: status.get('phase') == 'cancelled')

    resumed = client.post('/api/analysis/start', json={'bookId': book['id']})
    resumed.raise_for_status()
    completed = _wait(
        client,
        lambda status: status.get('phase') in ('completed', 'partial', 'failed'),
        timeout=60.0,
    )

    result = {
        'bookId': book['id'],
        'startedJobId': running.get('jobId'),
        'cancellingPhase': cancelling.get('phase'),
        'cancelled': cancelled.get('phase'),
        'resumedJobId': completed.get('jobId'),
        'finalPhase': completed.get('phase'),
        'resultCount': completed.get('resultCount'),
        'oldJobNotReplaced': running.get('jobId') != completed.get('jobId'),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
