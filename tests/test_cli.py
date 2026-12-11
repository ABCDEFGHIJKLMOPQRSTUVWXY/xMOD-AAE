# -*- coding: utf-8 -*-
"""CLI 就绪探测地址（P5-01）：访问地址 → /api/health，不得拼出双斜杠。"""
from xmod_aae.cli import _health_url


def test_health_url_drops_query_and_trailing_slash():
    assert (
        _health_url("http://127.0.0.1:5173/?token=abc")
        == "http://127.0.0.1:5173/api/health"
    )


def test_health_url_works_without_trailing_slash():
    assert (
        _health_url("http://127.0.0.1:5173?token=abc")
        == "http://127.0.0.1:5173/api/health"
    )


def test_health_url_never_yields_double_slash():
    """回归：``//api/health`` 让就绪探测永远 404，浏览器也就永远不会自动打开。"""
    url = _health_url("http://127.0.0.1:5173/?token=abc")
    assert "//api/health" not in url
