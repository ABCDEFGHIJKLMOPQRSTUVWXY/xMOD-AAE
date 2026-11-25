# -*- coding: utf-8 -*-
import os
import socket
import sys
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from tts_engine.cache_manager import CacheManager  # noqa: E402
from tests.fixtures import corpus  # noqa: E402
from tests.fixtures.doubles import (  # noqa: E402
    FakeCancelled,
    FakeKeyring,
    FakeLLM,
    FakeTTSDriver,
    FakeTTSFailure,
    wav_bytes,
)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


# ── 契约头默认值：测试客户端模拟真实 Web 页面 ────────────────────────
@pytest.fixture(autouse=True)
def default_contract_header(monkeypatch):
    """P5-06 关闭过渡窗口后，不带契约头的请求会被 409 拒绝。

    真实 Web 页面每个请求都带 X-Contract-Version；测试里的 TestClient 默认也带，
    需要测不匹配的用例仍可在请求里显式覆盖。
    """
    from fastapi.testclient import TestClient

    from server.contracts import CONTRACT_VERSION

    original = TestClient.__init__

    def patched(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        headers.setdefault("X-Contract-Version", str(CONTRACT_VERSION))
        kwargs["headers"] = headers
        return original(self, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", patched)


# ── 隔离（autouse）：数据目录、密钥、网络 ────────────────────────────
@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path, monkeypatch):
    """把应用数据根目录重定向到 tmp_path：books/cache/store.db/secrets.json 全部隔离。"""
    import config

    root = tmp_path / "app-data"
    monkeypatch.setenv(config.DATA_DIR_ENV, str(root))
    resolved = os.path.abspath(config.get_app_data_dir())
    assert resolved == os.path.abspath(str(root))
    return resolved


@pytest.fixture(autouse=True)
def isolated_secret_store(tmp_path, monkeypatch):
    """把密钥存储重定向到 tmp_path，测试永不触碰真实用户凭据。

    ``secret_store`` 的 ``_secret_path()`` 每次调用都从 ``config.get_app_data_dir()``
    重新解析，因此这里只要 monkeypatch 该函数即可完全隔离——本机未安装
    keyring 时它会直接写 ``%APPDATA%/xMOD-AAE/secrets.json``，导致测试既
    污染真实密钥（曾残留 ``llm_api_key``），又受该目录写权限影响而失败。
    """
    import secret_store

    path = os.path.join(str(tmp_path), "secrets.json")
    monkeypatch.setattr(secret_store, "_secret_path", lambda: path)
    return path


@pytest.fixture(autouse=True)
def isolated_keyring(monkeypatch):
    """替换系统凭据库：``set_secret`` 不再写入 Windows 凭据管理器。"""
    import secret_store

    fake = FakeKeyring()
    monkeypatch.setattr(secret_store, "keyring", fake)
    return fake


@pytest.fixture(autouse=True)
def blocked_network(monkeypatch):
    """默认禁止外网：非 loopback 的 socket 连接直接失败，并记录尝试目标。"""
    attempts: list = []
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def _host(address):
        return address[0] if isinstance(address, tuple) else str(address)

    def _guard(address):
        attempts.append(address)
        if _host(address) not in _LOOPBACK_HOSTS:
            raise RuntimeError(f"测试默认禁止外网调用：{address}（P0-02 网络替身）")

    def guarded_connect(self, address, *args, **kwargs):
        _guard(address)
        return real_connect(self, address, *args, **kwargs)

    def guarded_create(address, *args, **kwargs):
        _guard(address)
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create)
    return attempts


# ── 替身与语料 ──────────────────────────────────────────────────────
@pytest.fixture
def fake_llm():
    return FakeLLM()


@pytest.fixture
def make_llm():
    return FakeLLM


@pytest.fixture
def fake_tts():
    return FakeTTSDriver()


@pytest.fixture
def make_tts():
    return FakeTTSDriver


@pytest.fixture
def wav_factory():
    return wav_bytes


@pytest.fixture(scope="session")
def large_novel_text() -> str:
    """百万字级合成样本（进程内构建一次）。"""
    return corpus.synthetic_novel(total_chars=1_000_000)


@pytest.fixture
def tmp_cache():
    with tempfile.TemporaryDirectory() as tmpdir:
        cache = CacheManager(tmpdir, max_size_mb=1)
        yield cache


# ── 测试小说 A fixtures（tests/fixtures/test_novel_a.py）────────────
@pytest.fixture
def test_novel() -> str:
    """完整测试小说 A 全文（V1 风格：章节标题行 + 空行分隔段落）。"""
    from tests.fixtures.test_novel_a import FULL_TEXT

    return FULL_TEXT


@pytest.fixture
def test_novel_chapters():
    from tests.fixtures.test_novel_a import CHAPTERS

    return CHAPTERS


@pytest.fixture
def test_novel_ground_truth():
    from tests.fixtures.test_novel_a import GROUND_TRUTH

    return GROUND_TRUTH


@pytest.fixture
def test_novel_entities():
    from tests.fixtures.test_novel_a import ENTITIES

    return ENTITIES


@pytest.fixture
def test_novel_scenes():
    from tests.fixtures.test_novel_a import SCENES

    return SCENES
