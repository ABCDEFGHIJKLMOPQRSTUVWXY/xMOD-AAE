# -*- coding: utf-8 -*-
"""无头播放会话（Web 端状态机，客户端 ack 驱动；语义移植 PlaybackController）。

Qt 版由 pygame 播放计时 + QTimer 轮询驱动；Web 版音频播放/节奏在浏览器
（HTMLAudio），Python 侧只保留「排序/预载/合成 + 何时请客户端播放」的决策。
与 Qt 控制器对齐的关键语义（tests/server/test_playback.py 逐条移植）：

1. 首播已缓存 → 立即起播（发 chunk_changed/progress/play）；
2. 首播未合成 → 等待（buffering），就绪回调自动起播；
3. wrong-index ready 在等待时忽略；
4. 等待中的目标 chunk 就绪即起播（tick 重试路径等价）；
5. 播完自动进下一句；下一句未就绪则等，就绪即播；
6. 播到末尾收尾（playback_finished + state 复位）；
7. 合成失败只报一次错误并停播；
8. next/prev/seek 立即起播目标（就绪时）；
9. stop/seek 清空等待并取消预载；再次 play 可重试（失败标记/错误守卫复位）。

服务端是「决策器」，事件经 emit 到 SSE hub：
    play{index,url,rate} / pause / resume / stop / buffering{index} /
    ready{index} / chunk_changed{index,paraIndex,start,end} /
    progress_updated{index,total} / state_changed{playing,paused} /
    playback_finished / playback_error{message}
客户端 ack 回注：chunk_started / chunk_ended / audio_error。
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class SessionChunk:
    """一次合成的可播放单元（含运行时就绪状态，独立于 reader JSON）。"""

    index: int
    para_index: int
    start: int
    end: int
    text: str
    # 字段名必须与 tts_engine.segment_builder.ChunkInfo 一致：预载核心按
    # ``getattr(chunk, "driver_id", "")`` 解析驱动，改名会静默回落默认引擎。
    driver_id: str
    voice_id: str
    voice_params: dict | None = None
    speaker: str = ""
    mp3_path: str = ""
    failed: bool = False
    duration_ms: float = 0.0
    ready_event: threading.Event = field(default_factory=threading.Event)

    @classmethod
    def from_view(cls, c: dict) -> "SessionChunk":
        return cls(
            index=int(c["index"]),
            para_index=int(c["paraIndex"]),
            start=int(c["start"]),
            end=int(c["end"]),
            text=c["text"],
            driver_id=c.get("driver") or "edge-tts",
            voice_id=c["voiceId"],
            voice_params=c.get("voiceParams"),
        )


def chunks_from_view(view: dict) -> list[SessionChunk]:
    """reader_service 章节视图 → 播放会话 chunk 列表。"""
    return [SessionChunk.from_view(c) for c in view.get("chunks", [])]


@dataclass
class PlaybackSnapshot:
    loaded: bool = False
    session_id: str = ""
    generation: int = 0
    version: int = 0
    active_client_id: str = ""
    pending_play_request_id: str | None = None
    book_id: str | None = None
    chapter_index: int = 0
    chapter_title: str = ""
    chunk_index: int = 0
    total_chunks: int = 0
    playing: bool = False
    paused: bool = False
    waiting: int | None = None
    speed: float = 1.0
    volume: float = 0.8
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "loaded": self.loaded,
            "sessionId": self.session_id,
            "generation": self.generation,
            "version": self.version,
            "activeClientId": self.active_client_id,
            "pendingPlayRequestId": self.pending_play_request_id,
            "bookId": self.book_id,
            "chapterIndex": self.chapter_index,
            "chapterTitle": self.chapter_title,
            "chunkIndex": self.chunk_index,
            "totalChunks": self.total_chunks,
            "playing": self.playing,
            "paused": self.paused,
            "waiting": self.waiting,
            "speed": self.speed,
            "volume": self.volume,
            "error": self.error,
        }


class PlaybackSession:
    """单会话状态机（全局单例，锁保护；音频就绪由 preload 线程回调驱动）。"""

    def __init__(
        self,
        emit: Callable[[str, Any], None] | None = None,
        start_preload: Callable[["PlaybackSession", int], None] | None = None,
    ) -> None:
        self._sink = emit or (lambda event, data: None)
        self._start_preload = start_preload or self._default_start_preload
        self._lock = threading.RLock()

        self.book_id: str = ""
        self.chapter_index: int = 0
        self.chapter_title: str = ""
        self.chunks: list[SessionChunk] = []
        self.chunk_index: int = 0
        self.is_playing: bool = False
        self.is_paused: bool = False
        self.speed: float = 1.0
        self.volume: float = 0.8
        self._waiting_start: int | None = None
        self._error_emitted: bool = False
        self._last_error: str | None = None

        self._cache_manager: Any = None
        self._driver_manager: Any = None
        self._default_driver_id: str = "edge-tts"
        self._preload_thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._store: Any = None  # 可选：ack 起播时持久化进度
        # P3-07：预载计划代次（旧计划的回调不得推动新播放）
        self._preload_token: int = 0
        # P3-07：当前在播音频文件（缓存淘汰/清空要跳过它）
        self._current_audio_path: str | None = None
        # P3-06：播放协议四标识与代次/版本
        self.session_id: str = ""
        self.generation: int = 0
        self.version: int = 0
        self.active_client_id: str = ""
        # 当前待确认指令（playRequestId 匹配才接受的 ACK 目标）
        self._pending: dict[str, Any] | None = None
        # P3-09：整书章数（章末自动续播的边界）与下一章视图加载器
        self.total_chapters: int = 0
        self._advance_chapter: Any = None

    # ── 配置 / 装载 ───────────────────────────────────────────────
    def configure(
        self,
        cache_manager: Any,
        driver_manager: Any,
        default_driver_id: str = "edge-tts",
        advance_chapter: Any = None,
    ) -> None:
        with self._lock:
            self._cache_manager = cache_manager
            self._driver_manager = driver_manager
            self._default_driver_id = default_driver_id
            if advance_chapter is not None:
                self._advance_chapter = advance_chapter

    def bind_store(self, store: Any) -> None:
        """绑定进度存储（ack 起播时持久化位置）。

        业务层只走这个公共入口，不直接写会话私有字段。
        """
        with self._lock:
            self._store = store

    def is_loaded(self, book_id: str) -> bool:
        """当前是否装载了指定书（删书等场景的公共判定入口）。"""
        with self._lock:
            return bool(book_id) and self.book_id == book_id

    def unload(self) -> None:
        """卸载已装载的书/章节（删书等场景）。

        停播 + 取消预载 + 清空装载状态并作废旧票据；调用方不得直接改
        book_id/chunks 等字段。
        """
        with self._lock:
            self.stop_locked()
            self.book_id = ""
            self.chapter_index = 0
            self.chapter_title = ""
            self.chunks = []
            self.chunk_index = 0
            self.total_chapters = 0
            self.session_id = ""
            self._waiting_start = None

    def load_chapter(
        self,
        book_id: str,
        chapter_index: int,
        chapter_title: str,
        chunks: list[SessionChunk],
        speed: float | None = None,
        start_index: int = 0,
        total_chapters: int = 0,
    ) -> None:
        with self._lock:
            self.stop_locked()
            self.session_id = uuid.uuid4().hex
            self.book_id = book_id
            self.chapter_index = chapter_index
            self.chapter_title = chapter_title
            self.chunks = chunks
            # P3-09：恢复「已确认起播位置」（越界钳制，避免脏位置让播放卡死）
            if start_index and chunks:
                self.chunk_index = max(0, min(int(start_index), len(chunks) - 1))
            else:
                self.chunk_index = 0
            if total_chapters:
                self.total_chapters = int(total_chapters)
            self._bump_generation()
            if speed is not None:
                self.speed = speed
            self._waiting_start = None
            self._error_emitted = False
            self._last_error = None

    # ── 用户控制（镜像 PlaybackController）───────────────────────
    def play(self) -> None:
        if not self.chunks:
            return
        with self._lock:
            if self.is_paused:
                self.is_paused = False
                self.is_playing = True
                self._emit("resume", None)
                self._emit_state()
                if self._waiting_start is not None:
                    self._begin_chunk(self._waiting_start)
                return
            if self.is_playing:
                return
            self._start_playback(self.chunk_index)

    def pause(self) -> None:
        with self._lock:
            if self.is_playing and not self.is_paused:
                self.is_paused = True
                self._emit("pause", None)
                self._emit_state()

    def stop(self) -> None:
        with self._lock:
            self.stop_locked()

    def next_chunk(self) -> None:
        with self._lock:
            if self.chunk_index + 1 < len(self.chunks):
                self.stop_locked()
                self.chunk_index += 1
                self._bump_generation()
                self._start_playback(self.chunk_index)

    def prev_chunk(self) -> None:
        with self._lock:
            if self.chunk_index > 0:
                self.stop_locked()
                self.chunk_index -= 1
                self._bump_generation()
                self._start_playback(self.chunk_index)

    def seek_to_chunk(self, chunk_index: int) -> bool:
        with self._lock:
            if not (0 <= chunk_index < len(self.chunks)):
                return False
            self.stop_locked()
            self.chunk_index = chunk_index
            self._bump_generation()
            self._start_playback(chunk_index)
            return True

    def set_speed(self, speed: float) -> None:
        with self._lock:
            if not self.is_playing:
                self.speed = float(speed)

    def set_volume(self, volume: float) -> None:
        with self._lock:
            self.volume = max(0.0, min(1.0, float(volume)))

    # ── 客户端 ack（P3-06：票据匹配才生效）──────────────────────
    def apply_ack(
        self,
        kind: str,
        index: int,
        ticket: dict[str, Any] | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        """执行一次客户端 ACK，返回 ``{applied, reason, version}``。

        票据（sessionId/generation/playRequestId[/audioChunkId]）必须齐全：
        与当前待确认指令不匹配 → ``applied=False`` 且**不推进正文**；缺票的旧客户端
        一律拒绝（P5-06 关闭过渡窗口）。重复结束 ACK 幂等。
        """
        with self._lock:
            if not ticket:
                return self._ack_result(False, "legacy_ack_rejected")
            if not self._ticket_matches(ticket):
                return self._ack_result(False, "stale_instruction")

            if kind == "started":
                if not self.is_playing:
                    return self._ack_result(False, "not_playing")
                if not (0 <= index < len(self.chunks)):
                    return self._ack_result(False, "invalid_index")
                if ticket and (self._pending or {}).get("index") != index:
                    # 票据相符但 index 与待确认指令不一致：旧指令的迟到 ACK
                    return self._ack_result(False, "stale_instruction")
                self.chunk_index = index
                self._waiting_start = None
                self._emit(
                    "progress_updated", {"index": index, "total": len(self.chunks)}
                )
                self._persist_position_locked(index)
                return self._ack_result(True, "started")

            if kind == "ended":
                if not self.is_playing or self.is_paused:
                    return self._ack_result(False, "not_playing")
                if ticket:
                    pending = self._pending or {}
                    if pending.get("index") != index:
                        return self._ack_result(False, "stale_instruction")
                    self._pending = None  # 指令已消费：重复结束不会再推进
                if index != self.chunk_index:
                    return self._ack_result(False, "stale_index")
                next_index = index + 1
                if next_index >= len(self.chunks):
                    self._on_playback_complete_locked()
                    return self._ack_result(True, "finished")
                self._begin_chunk(next_index)
                return self._ack_result(True, "advanced")

            if kind == "audio_error":
                if not self.is_playing or self.is_paused:
                    return self._ack_result(False, "not_playing")
                self._fail_playback(message or f"音频播放失败（第 {index + 1} 句）")
                return self._ack_result(True, "failed")

            return self._ack_result(False, "unknown_kind")

    def _ticket_matches(self, ticket: dict[str, Any]) -> bool:
        pending = self._pending
        if not pending:
            return False
        if str(ticket.get("sessionId") or "") != self.session_id:
            return False
        try:
            if int(ticket.get("generation", -1)) != self.generation:
                return False
        except (TypeError, ValueError):
            return False
        if str(ticket.get("playRequestId") or "") != str(
            pending.get("playRequestId") or ""
        ):
            return False
        chunk_id = str(ticket.get("audioChunkId") or "")
        if chunk_id and chunk_id != str(pending.get("audioChunkId") or ""):
            return False
        return True

    def _ack_result(self, applied: bool, reason: str) -> dict[str, Any]:
        return {"applied": applied, "reason": reason, "version": self.version}

    def _persist_position_locked(self, index: int) -> None:
        """真实起播即持久化进度（GUI 语义：位置反映到达过的章节/句）。"""
        if not getattr(self, "_store", None) or not self.book_id:
            return
        try:
            self._store.update_position(self.book_id, self.chapter_index, index)
        except Exception:
            pass

    # ── 快照 ─────────────────────────────────────────────────────
    def snapshot(self) -> PlaybackSnapshot:
        with self._lock:
            pending = self._pending or {}
            return PlaybackSnapshot(
                loaded=bool(self.book_id),
                session_id=self.session_id,
                generation=self.generation,
                version=self.version,
                active_client_id=self.active_client_id,
                pending_play_request_id=pending.get("playRequestId"),
                book_id=self.book_id or None,
                chapter_index=self.chapter_index,
                chapter_title=self.chapter_title,
                chunk_index=self.chunk_index,
                total_chunks=len(self.chunks),
                playing=self.is_playing,
                paused=self.is_paused,
                waiting=self._waiting_start,
                speed=self.speed,
                volume=self.volume,
                error=self._last_error,
            )

    # ── 计划失效（P3-08）─────────────────────────────────────────
    def invalidate_plan(self, rebuild: Any = None, reason: str = "") -> dict[str, Any]:
        """重建当前章的音频计划：停播 → 按 rebuild(book, chapter) 重新取视图 → 停在同一条。

        声音/驱动/人工归属/有效结果变化后由 ``deps.invalidate_playback_plan`` 调用；
        没有装载章节时是幂等空操作。
        """
        with self._lock:
            book_id = self.book_id
            chapter_index = self.chapter_index
            chunk_index = self.chunk_index
            speed = self.speed
            if not book_id:
                return {
                    "rebuilt": False,
                    "reason": reason,
                    "bookId": "",
                    "chapterIndex": 0,
                    "chunkIndex": 0,
                    "error": None,
                }

            self.stop_locked()  # 释放在播文件、取消预载、开新代次
            rebuilt = False
            error: str | None = None
            if rebuild is not None:
                try:
                    view = rebuild(book_id, chapter_index)
                    chunks = chunks_from_view(view)
                    self.book_id = book_id
                    self.chapter_index = chapter_index
                    self.chapter_title = view.get("title", self.chapter_title)
                    self.chunks = chunks
                    self.chunk_index = min(chunk_index, max(len(chunks) - 1, 0))
                    self.speed = speed
                    rebuilt = True
                except Exception as exc:  # noqa: BLE001 - 重建失败保留旧计划
                    error = f"{type(exc).__name__}: {exc}"
            self._emit_state()
            return {
                "rebuilt": rebuilt,
                "reason": reason,
                "bookId": book_id,
                "chapterIndex": chapter_index,
                "chunkIndex": self.chunk_index,
                "error": error,
            }

    def audio_path(
        self,
        index: int,
        *,
        book_id: str | None = None,
        chapter_index: int | None = None,
        play_request_id: str | None = None,
    ) -> str | None:
        """校验章节和播放指令后取音频，未就绪或越界时返回 None。"""
        with self._lock:
            if book_id is not None and (
                self.book_id != book_id or self.chapter_index != chapter_index
            ):
                raise LookupError("会话章节不匹配")
            pending = self._pending or {}
            if play_request_id is not None and (
                pending.get("playRequestId") != play_request_id
                or pending.get("index") != index
            ):
                raise LookupError("播放指令已失效")
            if not (0 <= index < len(self.chunks)):
                return None
            chunk = self.chunks[index]
            if chunk.ready_event.is_set() and chunk.mp3_path:
                return chunk.mp3_path
            return None

    # ── 内部状态机（镜像 controller._start_playback/_begin_chunk）──
    def _start_playback(self, chunk_index: int) -> None:
        # 用户显式起播可重试此前失败 chunk：复位失败标记与一次性错误守卫
        for chunk in self.chunks:
            chunk.failed = False
        self._error_emitted = False
        self._last_error = None
        self._waiting_start = None
        self.is_playing = True
        self.is_paused = False

        self._emit_state()
        self._ensure_preload(chunk_index)
        self._begin_chunk(chunk_index)

    def _begin_chunk(self, chunk_index: int) -> bool:
        chunk = self.chunks[chunk_index]
        if chunk.ready_event.is_set() and chunk.mp3_path:
            self.chunk_index = chunk_index
            self._waiting_start = None
            self._emit_chunk_changed(chunk)
            self._emit(
                "progress_updated", {"index": chunk_index, "total": len(self.chunks)}
            )
            self._emit_play(chunk)
            return True

        if chunk.failed:
            self._waiting_start = None
            self._fail_playback(self._failure_message(chunk_index, chunk))
            return False

        # 未合成：登记等待目标并确保预载线程在跑（就绪回调负责起播）
        self.chunk_index = chunk_index
        self._waiting_start = chunk_index
        self._emit("buffering", {"index": chunk_index})
        self._ensure_preload(chunk_index)
        return False

    def _on_wait_tick(self) -> None:
        """等待轮询（协议断线重连/客户端迟到时由外部调用）。"""
        with self._lock:
            if not self.is_playing or self.is_paused:
                return
            index = self._waiting_start
            if index is None or not (0 <= index < len(self.chunks)):
                self._waiting_start = None
                return
            self._ensure_preload(index)
            self._begin_chunk(index)

    def _on_chunk_ready(self, index: int, token: int | None = None) -> None:
        # 先做无锁的旧计划判定：取消时主线程持有锁在 join，旧回调不该再抢锁
        if token is not None and token != self._preload_token:
            return
        with self._lock:
            if token is not None and token != self._preload_token:
                return
            if not self.is_playing or self.is_paused:
                return
            if self._waiting_start is not None and index == self._waiting_start:
                self._begin_chunk(index)
                return
            # 非目标 chunk：仅广播 ready，客户端自行缓存
            self._emit("ready", {"index": index})

    def _on_chunk_failed(self, index: int, token: int | None = None) -> None:
        if token is not None and token != self._preload_token:
            return
        with self._lock:
            if token is not None and token != self._preload_token:
                return
            if not self.is_playing or self.is_paused:
                return
            if self._waiting_start != index:
                return
            chunk = self.chunks[index]
            if chunk.failed:
                self._waiting_start = None
                self._fail_playback(self._failure_message(index, chunk))

    def _on_playback_complete_locked(self) -> None:
        """末句结束：章末自动续下一章；书末才真正收尾（P3-09）。

        只有「有效结束 ACK」会走到这里（P3-06 的票据校验），重复结束 ACK 已在上面
        被丢弃，因此最后一句只会触发一次下一章。
        """
        if self._can_advance_chapter() and self._advance_to_next_chapter_locked():
            return
        self.stop_locked()
        self._emit("playback_finished", None)

    def _can_advance_chapter(self) -> bool:
        return bool(self.total_chapters) and self.chapter_index + 1 < self.total_chapters

    def _advance_to_next_chapter_locked(self) -> bool:
        """用注入的加载器重建下一章；失败则回落到书末收尾（不卡在等待态）。"""
        loader = self._advance_chapter
        if loader is None:
            return False
        next_index = self.chapter_index + 1
        try:
            view = loader(self.book_id, next_index)
        except Exception:  # noqa: BLE001 - 下一章读不到就不是“连续播放”场景
            return False
        chunks = chunks_from_view(view)
        if not chunks:
            return False
        # 章末事件只在下一章确实装载成功后才发：读不到/空章按书末收尾，
        # 不能先发 chapter_finished 再发 playback_finished（前端会双重收尾）
        self._emit("chapter_finished", None)
        self.stop_locked()
        self.chapter_index = next_index
        self.chapter_title = view.get("title", "")
        self.chunks = chunks
        self.chunk_index = 0
        self._bump_generation()
        self._emit("chapters_changed", {"bookId": self.book_id, "chapterIndex": next_index})
        self._start_playback(0)
        return True

    def stop_locked(self) -> None:
        """清空播放态 + 取消预载 + 新代次（调用方须持锁）。"""
        self._cancel_preload()
        self._switch_audio(None)
        self._bump_generation()
        self._waiting_start = None
        self.is_playing = False
        self.is_paused = False
        self._emit("stop", None)
        self._emit_state()

    # ── 预载线程 ─────────────────────────────────────────────────
    def _ensure_preload(self, from_index: int) -> None:
        if self._start_preload is not None:
            self._start_preload(self, from_index)

    def _default_start_preload(self, _session, from_index: int) -> None:
        self._start_preload_thread(from_index)

    def _start_preload_thread(self, from_index: int) -> None:
        thread = self._preload_thread
        if thread is not None and thread.is_alive():
            return
        from server.preloader import synthesize_range

        self._cancel_event = threading.Event()
        token = self._bump_preload_token()
        self._preload_thread = threading.Thread(
            target=synthesize_range,
            args=(
                self.chunks,
                from_index,
                self._cache_manager,
                self._driver_manager,
                self._default_driver_id,
            ),
            kwargs={
                "speed": self.speed,
                "on_ready": lambda index: self._on_chunk_ready(index, token),
                "on_failed": lambda index: self._on_chunk_failed(index, token),
                "is_cancelled": self._cancel_event.is_set,
                "inter_chunk_sleep": 0.0,
                "read_duration": None,
            },
            daemon=True,
        )
        self._preload_thread.start()

    def _cancel_preload(self) -> None:
        # 先作废代次再等线程：旧回调即使跑到也会被丢弃，join 不会因为抢锁而卡满超时
        self._bump_preload_token()
        self._cancel_event.set()
        thread = self._preload_thread
        self._preload_thread = None
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=1.0)

    # ── 协议：版本 / 代次 / 客户端 / 指令 ────────────────────────
    def _emit(self, event: str, data: Any = None) -> None:
        """统一事件出口：递增单调版本，并给带数据的事件补会话/代次/版本。"""
        self.version += 1
        payload = data
        if data is not None:
            payload = {
                **data,
                "sessionId": self.session_id,
                "generation": self.generation,
                "version": self.version,
            }
        self._sink(event, payload)

    def _bump_generation(self) -> int:
        """切书/跳转/停止即新代次：旧指令的 ACK 一律失效，待确认指令清空。"""
        self.generation += 1
        self._pending = None
        return self.generation

    def claim_client(self, client_id: str, *, takeover: bool = False) -> bool:
        """登记活动客户端；返回是否成为（或保持）活动客户端。"""
        client_id = (client_id or "").strip()
        with self._lock:
            if not client_id:
                return True  # 未自报身份 = 过渡期旧客户端
            if self.active_client_id in ("", client_id):
                self.active_client_id = client_id
                return True
            if takeover:
                self.active_client_id = client_id
                self._bump_generation()
                return True
            return False

    def client_allowed(self, client_id: str) -> bool:
        """推进正文的控制/ACK 是否允许：未自报身份按过渡期放行。"""
        client_id = (client_id or "").strip()
        with self._lock:
            if not client_id:
                return True
            return self.active_client_id in ("", client_id)

    def _audio_chunk_id(self, chunk: "SessionChunk") -> str:
        """音频标识：有缓存管理器时用规范缓存键（P3-07），否则空串。"""
        cache = self._cache_manager
        getter = getattr(cache, "get_cache_key", None)
        if getter is None:
            return ""
        try:
            return getter(
                chunk.text, chunk.voice_id, self.speed, chunk.driver_id,
                chunk.voice_params,
            )
        except Exception:  # noqa: BLE001 - 标识缺失不该影响起播
            return ""

    def _bump_preload_token(self) -> int:
        """递增预载代次（旧计划的回调据此被丢弃）。"""
        self._preload_token += 1
        return self._preload_token

    def _switch_audio(self, path: str | None) -> None:
        """切换“在播文件”：登记新文件、释放旧文件（缓存淘汰跳过使用中的文件）。"""
        if path == self._current_audio_path:
            return
        cache = self._cache_manager
        previous = self._current_audio_path
        self._current_audio_path = path
        if cache is None:
            return
        releaser = getattr(cache, "release", None)
        marker = getattr(cache, "mark_in_use", None)
        if releaser is not None:
            try:
                releaser(previous)
            except Exception:  # noqa: BLE001 - 保护失败不影响播放
                pass
        if marker is not None:
            try:
                marker(path)
            except Exception:  # noqa: BLE001
                pass

    # ── 内部错误 / 事件 ───────────────────────────────────────────
    def _fail_playback(self, message: str) -> None:
        if self._error_emitted:
            return
        self._error_emitted = True
        self._last_error = message
        self.stop_locked()
        self._emit("playback_error", {"message": message})

    @staticmethod
    def _failure_message(index: int, chunk: SessionChunk) -> str:
        snippet = (chunk.text or "").strip()[:30]
        return (
            f"音频合成失败（第 {index + 1} 句：{snippet}…）。"
            "请检查 TTS 引擎设置与网络后重新播放。"
        )

    def _emit_state(self) -> None:
        self._emit(
            "state_changed",
            {
                "playing": self.is_playing,
                "paused": self.is_paused,
                "bookId": self.book_id or None,
                "chapterIndex": self.chapter_index,
                "chapterTitle": self.chapter_title,
                "chunkIndex": self.chunk_index,
                "totalChunks": len(self.chunks),
                # P4 复核：接管后旧标签页必须知道控制权已换人，否则它本地
                # 音频会继续出声（服务端无法直接命令浏览器停播）。
                "activeClientId": self.active_client_id,
            },
        )

    def broadcast_state(self) -> None:
        """公开的状态广播：接管后用它把新的活动客户端告诉所有标签页。"""
        with self._lock:
            self._emit_state()

    def _emit_chunk_changed(self, chunk: SessionChunk) -> None:
        self._emit(
            "chunk_changed",
            {
                "index": chunk.index,
                "paraIndex": chunk.para_index,
                "start": chunk.start,
                "end": chunk.end,
            },
        )

    def _emit_play(self, chunk: SessionChunk) -> None:
        self._switch_audio(getattr(chunk, "mp3_path", "") or None)
        play_request_id = uuid.uuid4().hex[:12]
        url = (
            f"/api/audio/books/{self.book_id}/chapters/{self.chapter_index}"
            f"/chunks/{chunk.index}?playRequestId={play_request_id}"
        )
        audio_chunk_id = self._audio_chunk_id(chunk)
        # 当前待确认指令：ACK 的 sessionId/generation/playRequestId 必须与它一致
        self._pending = {
            "playRequestId": play_request_id,
            "audioChunkId": audio_chunk_id,
            "index": chunk.index,
        }
        self._emit(
            "play",
            {
                "index": chunk.index,
                "url": url,
                "rate": self.speed,
                "playRequestId": play_request_id,
                "audioChunkId": audio_chunk_id,
            },
        )
