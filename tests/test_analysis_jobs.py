# -*- coding: utf-8 -*-
"""P1-05：任务状态持久化、单执行槽、取消语义与中断恢复。"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from character_engine.character_store import CharacterStore
from server.analysis_jobs import (
    AnalysisJobManager,
    DefaultJobPublisher,
    JobCancelled,
    JobConflictError,
)
from storage.repository import AnalysisRepository


def _wait(predicate, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class StubPublisher:
    """可控发布方：quick / block / wait_cancel。"""

    def __init__(self, mode: str = "quick") -> None:
        self.mode = mode
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()

    def run(self, job, deps, progress, cancel_check):
        self.calls += 1
        progress(1, 2, "块 1")
        self.started.set()
        if self.mode == "block":
            self.release.wait(5)
            return 2
        if self.mode == "wait_cancel":
            deadline = time.time() + 5
            while time.time() < deadline:
                if cancel_check():
                    raise JobCancelled()
                time.sleep(0.01)
            raise AssertionError("取消信号没有到达发布方")
        return 2


class _Deps:
    def __init__(self, store):
        self.store = store
        self.playback = None
        self.driver_manager = None
        self.current_driver_id = "edge-tts"


@pytest.fixture()
def env(tmp_path):
    db_path = str(tmp_path / "store.db")
    store = CharacterStore(db_path)
    store.init_db()
    store.add_book("b1", "测试书", str(tmp_path / "novel.txt"))

    def repo_factory():
        return AnalysisRepository(db_path)

    events: list = []

    def emit(event, data=None):
        events.append((event, data))

    yield store, repo_factory, emit, events
    store.close()


def _manager(repo_factory, emit, publisher):
    store = None
    deps_provider = lambda: _Deps(store)  # noqa: E731
    return AnalysisJobManager(
        emit,
        deps_provider,
        publisher=publisher,
        repo_factory=repo_factory,
    )


def test_job_state_is_persisted_and_completes(env):
    _store, repo_factory, emit, events = env
    publisher = StubPublisher("quick")
    manager = _manager(repo_factory, emit, publisher)

    job = manager.start_full("b1")
    assert manager.wait_for_idle(5)

    repo = repo_factory()
    try:
        row = repo.get_job(job.job_id)
        assert row["state"] == "completed"
        assert row["result_count"] == 2
        assert row["finished_at"]
        status = manager.status()
        assert status["jobId"] == job.job_id
        assert status["phase"] == "completed"
        assert status["state"] == "done", "旧前端只认识 done/running/failed/cancelled"
        assert status["resultCount"] == 2
    finally:
        repo.close()

    status_events = [data for (event, data) in events if event == "analysis_status"]
    assert status_events and all(data.get("jobId") == job.job_id for data in status_events)


def test_second_start_is_rejected_while_running(env):
    _store, repo_factory, emit, _events = env
    publisher = StubPublisher("block")
    manager = _manager(repo_factory, emit, publisher)

    manager.start_full("b1")
    assert publisher.started.wait(5)

    with pytest.raises(JobConflictError):
        manager.start_full("b1")
    with pytest.raises(JobConflictError):
        manager.start_reanalyze("b1", ["ch0:p0:s1"])

    publisher.release.set()
    assert manager.wait_for_idle(5)


def test_partial_job_reports_unpublished_chunks(env):
    _store, repo_factory, emit, _events = env

    def run(**kwargs):
        kwargs["progress"](4, 4, "正在汇总")
        return {"result_count": 2, "partial": True, "failed": 1}

    manager = _manager(repo_factory, emit, SimpleNamespace(run=run))
    manager.start_full("b1")
    assert manager.wait_for_idle(5)
    status = manager.status()
    assert status["phase"] == "partial"
    assert "1 个文本块未通过校验" in status["message"]


def test_cancel_marks_cancelling_then_cancelled_and_frees_slot(env):
    _store, repo_factory, emit, _events = env
    publisher = StubPublisher("wait_cancel")
    manager = _manager(repo_factory, emit, publisher)

    job = manager.start_full("b1")
    assert publisher.started.wait(5)
    repo = repo_factory()
    try:
        assert _wait(lambda: repo.get_job(job.job_id)["state"] == "running")
    finally:
        repo.close()

    status = manager.cancel()
    assert status["phase"] == "cancelling", "取消只进 cancelling，不是完成"
    assert status["state"] == "running"
    assert status.get("cancelling") is True

    assert manager.wait_for_idle(5)
    repo = repo_factory()
    try:
        assert repo.get_job(job.job_id)["state"] == "cancelled"
        assert repo.get_active_job() is None, "线程退出后执行槽必须释放"
    finally:
        repo.close()

    # 槽已释放：可以再启动
    publisher.mode = "quick"
    again = manager.start_full("b1")
    assert again.job_id != job.job_id
    assert manager.wait_for_idle(5)


def test_restart_marks_interrupted_without_rerunning(env):
    _store, repo_factory, emit, _events = env
    repo = repo_factory()
    try:
        identity = repo.ensure_book_identity("b1")
        repo.create_job(
            "job-old",
            "b1",
            identity["revision_id"],
            identity["chunk_plan_id"],
        )
        repo.update_job_state("job-old", "running")
    finally:
        repo.close()

    publisher = StubPublisher("quick")
    manager = _manager(repo_factory, emit, publisher)

    repo = repo_factory()
    try:
        row = repo.get_job("job-old")
        assert row["state"] == "interrupted"
        assert row["error_code"] == "process-interrupted"
    finally:
        repo.close()

    status = manager.status()
    assert status["phase"] == "interrupted"
    assert status.get("interrupted") is True
    assert publisher.calls == 0, "重启不得自动恢复任务（避免再次计费）"


class _Playback:
    def __init__(self, book_id: str = "b1") -> None:
        self.book_id = book_id
        self.unloaded = 0
        self.invalidated: list[str] = []

    def is_loaded(self, book_id: str) -> bool:
        return bool(book_id) and self.book_id == book_id

    def unload(self) -> None:
        self.unloaded += 1
        self.book_id = ""

    def invalidate_plan(self, rebuild=None, reason: str = "") -> dict:
        self.invalidated.append(reason)
        return {
            "rebuilt": rebuild is not None,
            "reason": reason,
            "bookId": self.book_id,
            "chapterIndex": 0,
            "chunkIndex": 0,
            "error": None,
        }


class _Driver:
    id = "edge-tts"

    def get_voices(self):
        return [{"name": "旁白"}]

    def get_default_narrator_voice(self):
        return "旁白"


class _DriverManager:
    def get_driver(self, driver_id):
        return _Driver() if driver_id in ("", "edge-tts") else None

    def get_current_driver(self):
        return _Driver()


def test_apply_results_rebuilds_plan_without_unloading(env):
    """分析完成只重建计划、不卸载会话：前端快照不会 stale（seek 400 事故回归）。"""
    store, _repo_factory, emit, events = env
    playback = _Playback("b1")
    deps = SimpleNamespace(
        store=store,
        playback=playback,
        driver_manager=_DriverManager(),
        current_driver_id="edge-tts",
    )

    DefaultJobPublisher(emit).apply_results("b1", [], deps)

    assert playback.invalidated == ["analysis"], "必须按新音色重建计划"
    assert playback.unloaded == 0, "卸载会让死会话与前端快照脱节"
    assert any(name == "chapters_changed" for name, _data in events)
    assert any(name == "playback_plan_invalidated" for name, _data in events)


def test_apply_results_leaves_other_books_playback_alone(env):
    """当前装载的是别的书：不碰它的播放会话。"""
    store, _repo_factory, emit, events = env
    playback = _Playback("other-book")
    deps = SimpleNamespace(
        store=store,
        playback=playback,
        driver_manager=_DriverManager(),
        current_driver_id="edge-tts",
    )

    DefaultJobPublisher(emit).apply_results("b1", [], deps)

    assert playback.invalidated == []
    assert playback.unloaded == 0
