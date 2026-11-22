# -*- coding: utf-8 -*-
"""角色分析后台任务（全量/局部重分析，可取消，SSE 进度）。

镜像 GUI：CharacterAnalysisWorker / ReanalysisWorker（QThread）→ 线程内跑
``AnalysisService.analyze_book / reanalyze_range``；完成回调复刻 GUI
``_on_analysis_finished``/``_on_reanalysis_finished`` 的服务端等价物：
    - assign_voice 跳过已有 voice_id 的角色（保留人工选择）；
    - 无音色角色用 assign_voice 补齐（used_voices 去重，MiMo 生成音色描述）；
    - upsert 画像 → 写 voice_map（结构化，含旁白）→ 刷新 characters_updated
      与 chapters_changed 通知；同书播放会话作废（下次 /playback/load 重建）。

事件（SSE，经 hub.publish）：
    analysis_progress {bookId,current,total,message}
    analysis_status   {state, ...}（running/done/failed/cancelled）
    analysis_done     {bookId, kind, count}
    characters_updated {bookId}
    chapters_changed   {bookId}
"""
from __future__ import annotations

import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from .deps import AppDeps


@dataclass
class AnalysisJob:
    kind: str  # "full" | "reanalyze"
    book_id: str
    segment_ids: list[str] = field(default_factory=list)
    status: str = "running"  # running | done | failed | cancelled
    current: int = 0
    total: int = 0
    message: str = ""
    error: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)
    cancel_requested: bool = False
    result_count: int = 0


class AnalysisJobManager:
    """全局单任务管理器：一次只跑一个分析任务。"""

    def __init__(
        self,
        emit: Callable[[str, Any], None],
        deps_provider: Callable[[], AppDeps],
        service_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._emit = emit
        self._deps_provider = deps_provider
        self._service_factory = service_factory  # 测试注入用
        self._lock = threading.Lock()
        self._job: AnalysisJob | None = None

    # ── 任务控制 ─────────────────────────────────────────────────
    def start_full(self, book_id: str) -> AnalysisJob:
        return self._start(AnalysisJob(kind="full", book_id=book_id))

    def start_reanalyze(self, book_id: str, segment_ids: list[str]) -> AnalysisJob:
        return self._start(
            AnalysisJob(kind="reanalyze", book_id=book_id, segment_ids=segment_ids)
        )

    def _start(self, job: AnalysisJob) -> AnalysisJob:
        with self._lock:
            if self._job is not None and self._job.status == "running":
                raise RuntimeError("已有分析任务在运行")
            self._job = job
        self._emit(
            "analysis_status",
            {"state": "running", "kind": job.kind, "bookId": job.book_id},
        )
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def cancel(self) -> None:
        with self._lock:
            job = self._job
            if job is None or job.status != "running":
                return
            job.cancel_event.set()
            job.cancel_requested = True
            job.status = "cancelled"
        self._emit(
            "analysis_status",
            {"state": "cancelled", "bookId": job.book_id, "kind": job.kind},
        )

    def status(self) -> dict:
        with self._lock:
            job = self._job
        if job is None:
            return {"state": "idle"}
        return {
            "state": job.status,
            "kind": job.kind,
            "bookId": job.book_id,
            "segmentIds": list(job.segment_ids),
            "current": job.current,
            "total": job.total,
            "message": job.message,
            "error": job.error,
            "resultCount": job.result_count,
        }

    # ── 后台执行 ─────────────────────────────────────────────────
    def _run(self, job: AnalysisJob) -> None:
        deps = self._deps_provider()
        from services.analysis_service import AnalysisService

        from storage.repository import AnalysisRepository

        repo = AnalysisRepository(deps.store.db_path)
        try:
            if self._service_factory is not None:
                service = self._service_factory(deps, repo)
            else:
                service = AnalysisService.build(
                    deps.store, repo, deps.store.get_all_settings()
                )

            def progress(cur: int, total: int, message: str) -> None:
                job.current = cur
                job.total = total
                job.message = message
                self._emit(
                    "analysis_progress",
                    {
                        "bookId": job.book_id,
                        "current": cur,
                        "total": total,
                        "message": message,
                    },
                )

            if job.kind == "full":
                profiles, _segments = service.analyze_book(
                    job.book_id,
                    progress_cb=progress,
                    cancel_event=job.cancel_event,
                )
            else:
                chunk_ids = service.reanalyze_range(
                    job.book_id,
                    segment_ids=job.segment_ids,
                    progress_cb=progress,
                    cancel_event=job.cancel_event,
                )
                profiles = service.get_profiles(job.book_id)
                job.result_count = len(chunk_ids)

            if job.cancel_requested or job.cancel_event.is_set():
                self._finish(job, "cancelled")
                return

            # 全量/局部完成共用同一回填：补音色、写 voice_map、推刷新事件
            self._apply_analysis_results(job.book_id, profiles, deps)
            job.result_count = max(job.result_count, len(profiles))
            self._finish(job, "done", message=f"角色分析完成：{len(profiles)} 个角色")
        except Exception as exc:  # noqa: BLE001
            # 已请求取消：不因随后的失败覆盖 cancelled 状态
            if job.cancel_requested or job.cancel_event.is_set():
                self._finish(job, "cancelled")
            else:
                traceback.print_exc()
                self._finish(job, "failed", error=str(exc))
        finally:
            try:
                repo.close()
            except Exception:
                pass

    def _finish(
        self,
        job: AnalysisJob,
        status: str,
        message: str = "",
        error: str = "",
    ) -> None:
        job.status = status
        job.message = message or job.message
        job.error = error
        self._emit(
            "analysis_status",
            {"state": status, "bookId": job.book_id, "kind": job.kind,
             "error": error or None},
        )
        if status == "done":
            self._emit("analysis_done", {"bookId": job.book_id, "kind": job.kind})

    # ── 完成回填（镜像 GUI _on_analysis_finished / reanalysis）────
    def _apply_analysis_results(
        self, book_id: str, profiles, deps: AppDeps
    ) -> None:
        from character_engine.voice_mapper import assign_voice

        store = deps.store
        driver_manager = deps.driver_manager
        current_driver = driver_manager.get_current_driver()
        used_voices: set[str] = set()
        new_voice_meta: dict[str, dict] = {}

        # 跳过已配音角色（保留人工选择），已用音色先占位防重复
        for p in profiles:
            if p.voice_id:
                used_voices.add(p.voice_id)

        for p in profiles:
            if p.voice_id:
                continue
            _driver, voice_id, voice_params = assign_voice(
                p,
                current_driver.get_voices(),
                used_voices,
                driver_id=current_driver.id,
            )
            p.voice_id = voice_id
            used_voices.add(voice_id)
            new_voice_meta[p.name] = {
                "driver": _driver,
                "voice_id": voice_id,
                "voice_params": voice_params,
            }

        for p in profiles:
            store.upsert_character_profile(book_id, p)
        for name, meta in new_voice_meta.items():
            store.update_character_voice(
                book_id, name, meta["voice_id"], meta["driver"], meta["voice_params"]
            )

        # 结构化 voice_map（含旁白；角色取 characters 行现况）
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

        # 通知 + 同书播放会话作废
        self._emit("characters_updated", {"bookId": book_id})
        self._emit("chapters_changed", {"bookId": book_id})
        session = deps.playback
        if session is not None and session.book_id == book_id:
            with session._lock:
                session.stop_locked()
                session.book_id = ""
                session.chunks = []
                session.chapter_index = 0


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
    """测试用：清空单例任务管理器。"""
    global _manager
    if _manager is not None:
        _manager.cancel()
    _manager = None
