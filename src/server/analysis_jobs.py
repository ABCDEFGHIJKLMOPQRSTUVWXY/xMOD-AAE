# -*- coding: utf-8 -*-
"""角色分析后台任务：状态持久化、取消与中断恢复（P1-05）。

状态机（落 analysis_jobs 表，内存只保留工作线程句柄）：

    queued -> running -> completed | partial | failed
                      -> cancelling -> cancelled
    queued/running/cancelling 遇到进程异常退出 -> interrupted（启动时标记，不自动重跑）

不变式：

1. **一个执行槽**：活动任务（queued/running/cancelling）期间再启动 → JobConflictError。
2. **取消不是完成**：cancel 只把状态推进到 cancelling 并递增 cancel_seq；工作线程
   真正退出后才落 cancelled 并释放槽。
3. **不重复计费**：进程重启不会自动恢复中断任务，只标 interrupted，由用户显式继续。
4. **事件带 job_id**：旧任务的迟到状态事件不会替换新任务的显示。

发布动作走可注入的 publisher；P1-06 会用单块原子发布替换默认实现。
"""
from __future__ import annotations

import threading
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .deps import AppDeps

ACTIVE_STATES = ("queued", "running", "cancelling")

# 旧前端只认识这 5 个 state；新生命周期放在 phase 字段里，避免一次破坏两端。
_LEGACY_STATE = {
    "queued": "running",
    "running": "running",
    "cancelling": "running",
    "completed": "done",
    "partial": "done",
    "failed": "failed",
    "cancelled": "cancelled",
    "interrupted": "interrupted",
}


class JobConflictError(RuntimeError):
    """已有活动任务，拒绝启动新的分析。"""


class JobCancelled(RuntimeError):
    """发布方检测到取消，用于中止执行。"""


@dataclass
class AnalysisJob:
    job_id: str
    kind: str  # "full" | "reanalyze"
    book_id: str
    segment_ids: list[str] = field(default_factory=list)
    state: str = "queued"
    cancel_seq: int = 0
    current: int = 0
    total: int = 0
    message: str = ""
    error: str = ""
    result_count: int = 0
    cancel_event: threading.Event = field(default_factory=threading.Event)


class DefaultJobPublisher:
    """默认发布方：跑分析服务并回填角色/音色。

    P1-06 会把这里换成「单块原子发布」；在此之前它保持现有行为。
    """

    def __init__(self, emit: Callable[[str, Any], None] | None = None) -> None:
        self._emit = emit or (lambda event, data=None: None)

    def run(self, job: AnalysisJob, deps: AppDeps, progress, cancel_check) -> int:
        from services.analysis_service import AnalysisService
        from storage.repository import AnalysisRepository

        repo = AnalysisRepository(deps.store.db_path)
        try:
            service = AnalysisService.build(
                deps.store, repo, deps.store.get_all_settings()
            )
            identity = repo.get_book_identity(job.book_id) or {}
            job_context = {
                "job_id": job.job_id,
                "cancel_seq": job.cancel_seq,
                "manual_revision": repo.get_manual_revision(job.book_id),
                "revision_id": identity.get("current_revision_id"),
                "chunk_plan_id": identity.get("current_chunk_plan_id"),
            }
            if job.kind == "full":
                profiles, _segments = service.analyze_book(
                    job.book_id,
                    progress_cb=progress,
                    cancel_event=job.cancel_event,
                    job_context=job_context,
                )
                result_count = len(profiles)
            else:
                chunk_ids = service.reanalyze_range(
                    job.book_id,
                    segment_ids=job.segment_ids,
                    progress_cb=progress,
                    cancel_event=job.cancel_event,
                    job_context=job_context,
                )
                profiles = service.get_profiles(job.book_id)
                result_count = len(chunk_ids)

            if cancel_check():
                raise JobCancelled()

            summary = getattr(service, "last_run_summary", {}) or {}
            failed = int(summary.get("failed") or 0)
            processed = int(summary.get("processed") or 0)
            reused = int(summary.get("reused") or 0)
            if failed and not (processed or reused):
                raise RuntimeError(f"{failed} 个文本块未通过分析校验。{summary.get('error') or ''}")
            self.apply_results(job.book_id, profiles, deps)
            return {
                "result_count": max(result_count, len(profiles)),
                "partial": bool(summary.get("partial")),
                "stale": int(summary.get("stale", 0) or 0),
                "failed": failed,
                "processed": processed,
                "reused": reused,
            }
        finally:
            repo.close()

    # ── 完成回填（镜像 GUI _on_analysis_finished / reanalysis）──────
    def apply_results(self, book_id: str, profiles, deps: AppDeps) -> None:
        from character_engine.voice_mapper import assign_voice

        store = deps.store
        driver_manager = deps.driver_manager
        current_driver = driver_manager.get_current_driver()
        used_voices: set[str] = set()
        new_voice_meta: dict[str, dict] = {}

        # 跳过已配音角色（保留人工选择），已用音色先占位防重复
        for profile in profiles:
            if profile.voice_id:
                used_voices.add(profile.voice_id)

        for profile in profiles:
            if profile.voice_id:
                continue
            _driver, voice_id, voice_params = assign_voice(
                profile,
                current_driver.get_voices(),
                used_voices,
                driver_id=current_driver.id,
            )
            profile.voice_id = voice_id
            used_voices.add(voice_id)
            new_voice_meta[profile.name] = {
                "driver": _driver,
                "voice_id": voice_id,
                "voice_params": voice_params,
            }

        for profile in profiles:
            store.upsert_character_profile(book_id, profile)
        for name, meta in new_voice_meta.items():
            store.update_character_voice(
                book_id, name, meta["voice_id"], meta["driver"], meta["voice_params"]
            )

        from .reader_service import _load_narrator_default

        narrator_driver, narrator_voice, narrator_params = _load_narrator_default(
            store, driver_manager, deps.current_driver_id
        )
        structured: dict[str, dict] = {
            "_narrator_": {
                "voice_id": narrator_voice,
                "driver": narrator_driver,
                "voice_params": narrator_params,
            }
        }
        for row in store.get_characters(book_id):
            name = row.get("canonical_name") or row.get("name")
            voice_id = row.get("voice_id") or ""
            if name and voice_id:
                structured[name] = {
                    "voice_id": voice_id,
                    "driver": row.get("driver") or "edge-tts",
                    "voice_params": row.get("voice_params") or None,
                }
        store.save_voice_map(book_id, structured)

        self._emit("characters_updated", {"bookId": book_id})
        self._emit("chapters_changed", {"bookId": book_id})
        self._refresh_playback(book_id, deps)

    def _refresh_playback(self, book_id: str, deps: AppDeps) -> None:
        """按新音色重建当前章的播放计划，**不卸载**会话。

        分析只改角色/音色/对白归属，正文没变。旧实现调 ``session.unload()``：
        服务端清空 ``book_id/chunks``，但前端本地快照仍是 ``loaded=true``，
        ``ensurePlaybackLoaded`` 因此判定「已装载」而不发 load，下一次点击定位就
        撞上空章节 → 400「chunk 越界」（2026-11-26 实际事故）。改为
        ``PlaybackSession.invalidate_plan``：保留书/章/句序号，用新音色重建 chunk
        列表，并广播 ``playback_plan_invalidated`` 让前端刷新快照、停掉旧音频。
        """
        session = deps.playback
        if session is None or not session.is_loaded(book_id):
            return
        from .reader_service import ReaderService

        reader = ReaderService(deps)
        try:
            session.invalidate_plan(
                rebuild=lambda bid, chapter: reader.build_chapter_view(bid, chapter),
                reason="analysis",
            )
        except Exception:  # noqa: BLE001 - 计划重建失败不该让分析发布整体失败
            traceback.print_exc()
        self._emit(
            "playback_plan_invalidated", {"reason": "analysis", "keys": ["analysis"]}
        )


class AnalysisJobManager:
    """全局单任务管理器：状态在库里，线程句柄在内存。"""

    def __init__(
        self,
        emit: Callable[[str, Any], None],
        deps_provider: Callable[[], AppDeps],
        service_factory: Callable[..., Any] | None = None,
        publisher: Any = None,
        repo_factory: Callable[[str], Any] | None = None,
        recover: bool = True,
    ) -> None:
        self._emit = emit
        self._deps_provider = deps_provider
        self._service_factory = service_factory
        self._publisher = publisher or DefaultJobPublisher(emit)
        self._repo_factory = repo_factory
        self._lock = threading.Lock()
        self._job: AnalysisJob | None = None
        self._thread: threading.Thread | None = None
        if recover:
            try:
                self.recover_interrupted()
            except Exception:
                traceback.print_exc()

    # ── 基础设施 ─────────────────────────────────────────────────
    def _repo(self):
        if self._repo_factory is not None:
            return self._repo_factory()
        from storage.repository import AnalysisRepository

        deps = self._deps_provider()
        return AnalysisRepository(deps.store.db_path)

    def recover_interrupted(self) -> list[str]:
        """启动时把非终态任务标 interrupted；不自动重跑（可能再次计费）。"""
        repo = self._repo()
        try:
            job_ids = repo.mark_interrupted_jobs()
        finally:
            repo.close()
        return job_ids

    # ── 任务控制 ─────────────────────────────────────────────────
    def start_full(self, book_id: str) -> AnalysisJob:
        return self._start("full", book_id, [])

    def start_reanalyze(self, book_id: str, segment_ids: list[str]) -> AnalysisJob:
        return self._start("reanalyze", book_id, list(segment_ids))

    def _start(self, kind: str, book_id: str, segment_ids: list[str]) -> AnalysisJob:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise JobConflictError("已有分析任务在运行")
            if self._job is not None and self._job.state in ACTIVE_STATES:
                raise JobConflictError("已有分析任务在运行")

        repo = self._repo()
        try:
            active = repo.get_active_job()
            if active is not None:
                # 进程内没有活线程却还有活动行：那是上一次进程崩溃/测试残留，
                # 标 interrupted 后允许启动新任务（不会自动重跑旧任务）。
                repo.mark_interrupted_jobs()
                active = repo.get_active_job()
            if active is not None:
                raise JobConflictError(f"已有分析任务在运行：{active['job_id']}")
            identity = repo.ensure_book_identity(book_id)
            job_id = uuid.uuid4().hex
            repo.create_job(
                job_id,
                book_id,
                identity["revision_id"],
                identity["chunk_plan_id"],
                kind=kind,
                segment_ids=segment_ids,
                manual_revision=repo.get_manual_revision(book_id),
            )
        finally:
            repo.close()

        job = AnalysisJob(
            job_id=job_id,
            kind=kind,
            book_id=book_id,
            segment_ids=list(segment_ids),
        )
        thread = threading.Thread(target=self._run, args=(job,), daemon=True)
        with self._lock:
            self._job = job
            self._thread = thread
        self._emit_status(job)
        thread.start()
        return job

    def cancel(self) -> dict:
        """请求取消：只进 cancelling；线程退出才落 cancelled。"""
        repo = self._repo()
        try:
            active = repo.get_active_job()
            if active is None:
                return self.status()
            job_id = active["job_id"]
            seq = repo.request_job_cancel(job_id)
        finally:
            repo.close()
        if not seq:
            return self.status()
        with self._lock:
            job = self._job
            if job is not None and job.job_id == job_id:
                job.cancel_seq = seq
                job.state = "cancelling"
                job.cancel_event.set()
        self._emit(
            "analysis_status",
            {
                "state": "running",
                "phase": "cancelling",
                "cancelling": True,
                "jobId": job_id,
                "bookId": active["book_id"],
                "kind": active["kind"],
            },
        )
        return self.status()

    def wait_for_idle(self, timeout: float = 10.0) -> bool:
        """等工作线程退出（测试与优雅关停用）。"""
        with self._lock:
            thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def shutdown(self, timeout: float = 5.0) -> bool:
        """应用退出：请求取消 + 有界等待；线程没退出就把任务标成 interrupted。

        返回线程是否在超时内退出。被标 interrupted 的任务保留在库里（下次启动可
        「继续」），不会被当成成功或删除。
        """
        self.cancel()
        if self.wait_for_idle(timeout):
            return True
        with self._lock:
            job = self._job
        if job is not None:
            try:
                self._finish(job, "interrupted", message="服务退出，任务中断")
            except Exception:  # noqa: BLE001 - 退出路径不抛异常
                pass
        return False

    def status(self) -> dict:
        repo = self._repo()
        try:
            row = repo.get_latest_job()
        finally:
            repo.close()
        if row is None:
            return {"state": "idle"}
        return self._job_payload(row)

    # ── 状态输出 ─────────────────────────────────────────────────
    @staticmethod
    def _job_payload(row: dict) -> dict:
        import json

        state = row["state"]
        payload = {
            "state": _LEGACY_STATE.get(state, "failed"),
            "phase": state,
            "jobId": row["job_id"],
            "kind": row["kind"],
            "bookId": row["book_id"],
            "segmentIds": json.loads(row.get("segment_ids_json") or "[]"),
            "current": row.get("current") or 0,
            "total": row.get("total") or 0,
            "message": row.get("message") or "",
            "error": row.get("error_message") or None,
            "resultCount": row.get("result_count") or 0,
            "cancelSeq": row.get("cancel_seq") or 0,
        }
        if state == "cancelling":
            payload["cancelling"] = True
        if state == "interrupted":
            payload["interrupted"] = True
        return payload

    def _emit_status(self, job: AnalysisJob, state: str | None = None) -> None:
        payload = {
            "state": _LEGACY_STATE.get(state or job.state, "failed"),
            "phase": state or job.state,
            "jobId": job.job_id,
            "kind": job.kind,
            "bookId": job.book_id,
            "current": job.current,
            "total": job.total,
            "message": job.message,
            "error": job.error or None,
            "resultCount": job.result_count,
        }
        self._emit("analysis_status", payload)

    # ── 后台执行 ─────────────────────────────────────────────────
    def cancel_check(self, job: AnalysisJob) -> bool:
        """取消判据：内存事件 + 库里的取消序号（防跨进程/重启后失效）。"""
        if job.cancel_event.is_set():
            return True
        repo = self._repo()
        try:
            return repo.get_job_cancel_seq(job.job_id) > job.cancel_seq
        finally:
            repo.close()

    def _progress(self, job: AnalysisJob, current: int, total: int, message: str) -> None:
        job.current = current
        job.total = total
        job.message = message
        repo = self._repo()
        try:
            repo.update_job_progress(
                job.job_id, current=current, total=total, message=message
            )
        finally:
            repo.close()
        self._emit(
            "analysis_progress",
            {
                "jobId": job.job_id,
                "bookId": job.book_id,
                "current": current,
                "total": total,
                "message": message,
            },
        )

    def _run(self, job: AnalysisJob) -> None:
        deps = self._deps_provider()
        repo = self._repo()
        try:
            repo.update_job_state(job.job_id, "running")
        finally:
            repo.close()
        job.state = "running"
        self._emit_status(job)

        try:
            outcome = self._publisher.run(
                job=job,
                deps=deps,
                progress=lambda cur, total, message: self._progress(
                    job, cur, total, message
                ),
                cancel_check=lambda: self.cancel_check(job),
            )
            if not isinstance(outcome, dict):
                outcome = {"result_count": outcome}
            job.result_count = int(outcome.get("result_count") or 0)
            if self.cancel_check(job):
                self._finish(job, "cancelled")
            elif outcome.get("partial"):
                failed = int(outcome.get("failed") or 0)
                stale = int(outcome.get("stale") or 0)
                details = []
                if failed:
                    details.append(f"{failed} 个文本块未通过校验")
                if stale:
                    details.append(f"{stale} 个文本块待更新")
                self._finish(
                    job,
                    "partial",
                    message="，".join(["已发布部分分析结果", *details]),
                )
            else:
                self._finish(
                    job, "completed", message=f"角色分析完成：{job.result_count} 个角色"
                )
        except JobCancelled:
            self._finish(job, "cancelled")
        except Exception as exc:  # noqa: BLE001
            if self.cancel_check(job):
                # 已请求取消：不因随后的失败覆盖 cancelled
                self._finish(job, "cancelled")
            else:
                traceback.print_exc()
                self._finish(job, "failed", error=str(exc))
        finally:
            with self._lock:
                if self._thread is threading.current_thread():
                    self._thread = None

    def _finish(self, job: AnalysisJob, state: str, message: str = "", error: str = "") -> None:
        job.state = state
        job.message = message or job.message
        job.error = error
        repo = self._repo()
        try:
            repo.update_job_state(
                job.job_id,
                state,
                error_message=error or None,
                finished=True,
            )
            repo.update_job_progress(
                job.job_id,
                current=job.current,
                total=job.total,
                message=job.message,
                result_count=job.result_count,
            )
        finally:
            repo.close()
        self._emit_status(job, state)
        if state in ("completed", "partial"):
            self._emit(
                "analysis_done",
                {
                    "jobId": job.job_id,
                    "bookId": job.book_id,
                    "kind": job.kind,
                    "count": job.result_count,
                },
            )


_manager: AnalysisJobManager | None = None


def get_manager() -> AnalysisJobManager:
    """模块级单任务管理器（端点用；测试可自行构造或 reset）。"""
    global _manager
    if _manager is None:
        from .deps import get_deps
        from .hub import get_hub

        _manager = AnalysisJobManager(get_hub().publish, get_deps)
    return _manager


def reset_manager() -> None:
    """测试用：清空单例任务管理器（不取消正在执行的任务线程）。"""
    global _manager
    _manager = None
