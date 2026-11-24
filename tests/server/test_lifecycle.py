# -*- coding: utf-8 -*-
"""P3-08：应用生命周期与播放计划失效。

覆盖完成条件：

- 同章改声音后重播使用新参数 → ``test_invalidate_plan_rebuilds_same_chapter`` /
  ``test_deps_invalidate_uses_reader_service``；
- 配置/视图版本一致 → 失效后 ``generation`` 递增、待确认指令清空（读快照可见）；
- 旧任务事件不影响新任务 → 任务事件带 ``jobId``（`test_job_events_carry_job_id`）+ 前端按
  jobId 丢弃旧终态（`web/src/stores/analysis.ts`，类型检查覆盖）；
- 启动失败与退出中断可恢复 → 单实例锁 ``test_instance_lock_* ``、退出
  ``test_manager_shutdown_marks_interrupted``；
- 默认仍是本地鉴权服务 → ``test_default_config_is_local_and_authenticated``。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.server.deps import init_deps, invalidate_playback_plan, reset_deps, shutdown_deps
from src.server.lifecycle import InstanceLock, InstanceLockError
from src.server.playback import PlaybackSession, SessionChunk, chunks_from_view
from src.server.reader_service import ReaderService
from tests.fixtures.reader_setup import BOOK_ID, seed_analyzed_store


def _chunk(index: int, voice: str) -> SessionChunk:
    chunk = SessionChunk(
        index=index, para_index=0, start=0, end=4, text=f"文本{index}",
        driver_id="edge-tts", voice_id=voice,
    )
    chunk.mp3_path = f"/cache/{index}-{voice}.mp3"
    chunk.ready_event.set()
    return chunk


def _view(voice: str) -> dict:
    return {
        "bookId": "book-a",
        "chapterIndex": 0,
        "title": "第一章",
        "totalChapters": 1,
        "revisionId": "rev-1",
        "revisionKind": "legacy",
        "paragraphs": [],
        "chunks": [
            {"index": 0, "paraIndex": 0, "start": 0, "end": 4, "text": "文本0",
             "driver": "edge-tts", "voiceId": voice, "voiceParams": None},
        ],
    }


# ── 单实例锁 ────────────────────────────────────────────────────────
def test_instance_lock_blocks_second_holder(tmp_path):
    first = InstanceLock(str(tmp_path)).acquire()
    try:
        with pytest.raises(InstanceLockError):
            InstanceLock(str(tmp_path)).acquire()
    finally:
        first.release()

    # 释放后可再次获取，锁文件本身不是问题
    second = InstanceLock(str(tmp_path)).acquire()
    second.release()


# ── 计划失效 ────────────────────────────────────────────────────────
def test_invalidate_plan_rebuilds_same_chapter(tmp_path):
    events: list[tuple[str, object]] = []
    session = PlaybackSession(emit=lambda e, d=None: events.append((e, d)),
                              start_preload=lambda _s, _i: None)
    session.load_chapter("book-a", 0, "第一章", [_chunk(0, "old-voice")])
    session.play()
    session._waiting_start = 0
    before_generation = session.generation

    result = session.invalidate_plan(
        rebuild=lambda book_id, chapter_index: _view("new-voice"),
        reason="test",
    )

    assert result["rebuilt"] is True
    assert result["bookId"] == "book-a"
    assert session.generation > before_generation, "失效必须开新代次"
    assert session.snapshot().pending_play_request_id is None
    assert not session.is_playing
    assert [chunk.voice_id for chunk in session.chunks] == ["new-voice"], \
        "重建后必须使用新音色"
    assert session.chunk_index == 0


def test_invalidate_plan_is_noop_without_chapter():
    session = PlaybackSession(emit=lambda *_: None)
    result = session.invalidate_plan(rebuild=lambda *_: _view("x"))
    assert result["rebuilt"] is False and result["bookId"] == ""


def test_deps_invalidate_uses_reader_service(tmp_path):
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    reset_deps()
    deps = init_deps(db_path=ctx["db_path"], cache_dir=str(tmp_path), store=ctx["store"])
    try:
        view = ReaderService(deps).build_chapter_view(BOOK_ID, 0)
        deps.playback.load_chapter(BOOK_ID, 0, view["title"], chunks_from_view(view))
        result = invalidate_playback_plan("test")
        assert result["rebuilt"] is True
        assert result["bookId"] == BOOK_ID
        assert len(deps.playback.chunks) == len(view["chunks"])
    finally:
        shutdown_deps()
        ctx["repo"].close()
        ctx["store"].close()
        reset_deps()


# ── 退出 ────────────────────────────────────────────────────────────
def test_shutdown_deps_is_idempotent(tmp_path):
    ctx = seed_analyzed_store(os.path.join(str(tmp_path), "store.db"), str(tmp_path))
    reset_deps()
    deps = init_deps(db_path=ctx["db_path"], cache_dir=str(tmp_path), store=ctx["store"])
    shutdown_deps()
    shutdown_deps()  # 重复调用不抛

    # 注意：不能再用 get_deps() —— 它在 store 为 None 时会按默认目录惰性重建
    assert deps.store is None and deps.analysis_repo is None
    ctx["repo"].close()
    reset_deps()


def test_manager_shutdown_marks_interrupted(monkeypatch):
    from src.server.analysis_jobs import get_manager, reset_manager

    manager = get_manager()
    monkeypatch.setattr(manager, "cancel", lambda: None)
    monkeypatch.setattr(manager, "wait_for_idle", lambda timeout=10.0: False)
    monkeypatch.setattr(
        manager, "_job",
        SimpleNamespace(job_id="job-1", book_id="book-a", kind="full", state="running"),
    )
    recorded: list[tuple[str, str]] = []
    monkeypatch.setattr(
        manager, "_finish",
        lambda job, state, message="", error="": recorded.append((state, message)),
    )

    assert manager.shutdown(timeout=0.01) is False
    assert recorded and recorded[0][0] == "interrupted"
    reset_manager()


# ── 默认本地鉴权 ────────────────────────────────────────────────────
def test_default_config_is_local_and_authenticated(tmp_path):
    from src.xmod_aae.cli import build_config, build_parser
    from src.server.app import create_app

    config = build_config(build_parser().parse_args([]))
    assert config.host == "127.0.0.1", "默认只监听本机"
    assert config.token, "默认必须生成一次性 token（本地鉴权）"

    client = TestClient(create_app(config))
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/settings", headers={"X-Auth-Token": config.token}).status_code in (200, 503)


def test_lifespan_lock_skipped_for_injected_data_dir(tmp_path, monkeypatch):
    from src.server.app import create_app
    from src.server.config import ServerConfig

    monkeypatch.setenv("XMOD_AAE_NO_INSTANCE_LOCK", "1")
    app = create_app(ServerConfig(port=0, token=""), db_path=str(tmp_path / "x.db"), cache_dir=str(tmp_path))
    with TestClient(app):
        assert app.state.instance_lock is None
