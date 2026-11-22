# -*- coding: utf-8 -*-
"""P0-02 自检：数据目录、密钥、网络与确定性替身真的隔离。

这些断言失败意味着后续任务拿到的基线不可信——测试可能读写真实用户库、
真实凭据库或外网。
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import wave

import pytest

from tests.fixtures import corpus
from tests.fixtures.doubles import FakeCancelled, FakeTTSDriver, FakeTTSFailure


def test_app_data_dir_points_into_tmp(isolated_app_data):
    import config

    root = os.path.abspath(isolated_app_data)
    assert os.path.abspath(config.get_app_data_dir()) == root
    for path in (config.get_db_path(), config.get_cache_dir(), config.get_books_dir()):
        assert os.path.abspath(path).startswith(root), path
    assert os.path.isdir(config.get_books_dir())


def test_app_data_dir_differs_from_real_appdata(isolated_app_data):
    real = os.path.abspath(os.path.join(os.environ.get("APPDATA", "~"), "xMOD-AAE"))
    assert os.path.abspath(isolated_app_data) != real


def test_secret_store_never_reaches_system_credential_store(isolated_keyring, isolated_app_data):
    import secret_store

    secret_store.set_secret("llm_api_key", "test-key")
    assert secret_store.get_secret("llm_api_key") == "test-key"
    assert isolated_keyring.store[("xMOD-AAE", "llm_api_key")] == "test-key"
    # 内存 keyring 命中后不走文件回落，隔离目录里不应出现 secrets.json
    assert not os.path.exists(os.path.join(isolated_app_data, "secrets.json"))

    secret_store.clear_secret("llm_api_key")
    assert secret_store.get_secret("llm_api_key") == ""


def test_external_network_is_blocked(blocked_network):
    with pytest.raises(RuntimeError, match="测试默认禁止外网调用"):
        socket.create_connection(("example.com", 80), timeout=0.1)
    assert blocked_network, "网络尝试应被记录"


def test_loopback_connections_still_work(blocked_network):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port), timeout=2)
        client.close()


def test_fake_tts_writes_playable_wav(tmp_path, make_tts):
    driver = make_tts(seconds=0.25)
    out = tmp_path / "sample.wav"
    assert driver.synthesize("你好", "fake-voice", str(out)) is True
    assert out.exists() and out.stat().st_size > 1024
    with wave.open(str(out), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getframerate() == 16000
        assert handle.getnframes() >= 16000 * 0.2
    assert driver.calls[0]["text"] == "你好"


def test_fake_tts_soft_and_hard_failures(tmp_path, make_tts):
    soft = make_tts(fail_times=1)
    assert soft.synthesize("一", "v", str(tmp_path / "a.wav")) is False
    assert soft.synthesize("一", "v", str(tmp_path / "a.wav")) is True

    hard = make_tts(fail_forever=True, raise_on_error=True)
    with pytest.raises(FakeTTSFailure):
        hard.synthesize("二", "v", str(tmp_path / "b.wav"))


def test_fake_tts_honours_cancel(tmp_path, make_tts):
    event = threading.Event()
    event.set()
    driver = make_tts(cancel_event=event)
    with pytest.raises(FakeCancelled):
        driver.synthesize("三", "v", str(tmp_path / "c.wav"))


def test_fake_llm_is_deterministic(fake_llm, make_llm):
    payload = json.loads(fake_llm.call("prompt-1"))
    assert payload == {"characters": [], "scenes": [], "attributions": []}
    assert len(fake_llm.requests) == 1

    queued = make_llm(responses=["A", "B"])
    assert (queued.call("1"), queued.call("2")) == ("A", "B")


def test_fake_llm_error_and_cancel(make_llm):
    failing = make_llm(error=RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        failing.call("p")

    event = threading.Event()
    event.set()
    cancelled = make_llm(cancel_event=event)
    with pytest.raises(FakeCancelled):
        cancelled.call("p")


def test_corpus_covers_encodings(tmp_path):
    utf8_path = tmp_path / "utf8.txt"
    gbk_path = tmp_path / "gbk.txt"
    corpus.write_file(str(utf8_path), corpus.SHORT_DIALOGUE, "utf-8")
    corpus.write_file(str(gbk_path), corpus.GBK_SAFE, "gbk")

    assert utf8_path.read_text(encoding="utf-8") == corpus.SHORT_DIALOGUE
    assert gbk_path.read_bytes().decode("gbk") == corpus.GBK_SAFE
    with pytest.raises(UnicodeEncodeError):
        corpus.gbk_bytes(corpus.EMOJI_LINES)


def test_corpus_samples_present():
    assert "李耀" in corpus.IDENTITY_REVEAL
    assert corpus.IDENTITY_REVEAL.index("李耀") > corpus.IDENTITY_REVEAL.index("黑影")
    assert "🎉" in corpus.EMOJI_LINES
    assert corpus.REPEATED_SENTENCES.count("风吹过窗台") == 40


def test_synthetic_novel_is_chaptered_and_long(large_novel_text):
    assert len(large_novel_text) >= 1_000_000
    assert large_novel_text.count("第1章 长卷") == 1
    assert "\n\n" in large_novel_text
    short = corpus.synthetic_novel(total_chars=5000, chapter_chars=1000)
    assert 5000 <= len(short) < 12_000

def test_delayed_doubles_model_late_responses(tmp_path, make_llm, make_tts):
    """迟到的 LLM/TTS 响应可被确定性复现（用于超时与陈旧响应用例）。"""
    llm = make_llm(delay=0.05)
    started = time.perf_counter()
    llm.call("prompt")
    assert time.perf_counter() - started >= 0.04

    driver = make_tts(delay=0.05)
    started = time.perf_counter()
    driver.synthesize("迟到的合成", "fake-voice", str(tmp_path / "late.wav"))
    assert time.perf_counter() - started >= 0.04


def test_fake_tts_registers_in_driver_manager(tmp_path):
    from tts_engine.drivers.manager import DriverManager

    manager = DriverManager()
    driver = FakeTTSDriver()
    manager.register(driver)
    assert manager.get_driver("fake-tts") is driver
    assert manager.get_driver("fake-tts").synthesize(
        "句", "fake-voice", str(tmp_path / "m.wav")
    ) is True
