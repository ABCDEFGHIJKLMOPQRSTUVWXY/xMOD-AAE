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
        self._emit = emit or (lambda event, data: None)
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

    # ── 配置 / 装载 ───────────────────────────────────────────────
    def configure(
        self,
        cache_manager: Any,
        driver_manager: Any,
        default_driver_id: str = "edge-tts",
    ) -> None:
        self._cache_manager = cache_manager
        self._driver_manager = driver_manager
        self._default_driver_id = default_driver_id

    def load_chapter(
        self,
        book_id: str,
        chapter_index: int,
        chapter_title: str,
        chunks: list[SessionChunk],
        speed: float | None = None,
    ) -> None:
        with self._lock:
            self.stop_locked()
            self.book_id = book_id
            self.chapter_index = chapter_index
            self.chapter_title = chapter_title
            self.chunks = chunks
            self.chunk_index = 0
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
                self._start_playback(self.chunk_index)

    def prev_chunk(self) -> None:
        with self._lock:
            if self.chunk_index > 0:
                self.stop_locked()
                self.chunk_index -= 1
                self._start_playback(self.chunk_index)

    def seek_to_chunk(self, chunk_index: int) -> bool:
        with self._lock:
            if not (0 <= chunk_index < len(self.chunks)):
                return False
            self.stop_locked()
            self.chunk_index = chunk_index
            self._start_playback(chunk_index)
            return True

    def set_speed(self, speed: float) -> None:
        with self._lock:
            if not self.is_playing:
                self.speed = float(speed)

    def set_volume(self, volume: float) -> None:
        with self._lock:
            self.volume = max(0.0, min(1.0, float(volume)))

    # ── 客户端 ack（替代 pygame 结束事件）────────────────────────
    def ack_chunk_started(self, index: int) -> None:
        with self._lock:
            if not self.is_playing:
                return
            self.chunk_index = index
            self._waiting_start = None
            self._emit("progress_updated", {"index": index, "total": len(self.chunks)})
            self._persist_position_locked(index)

    def _persist_position_locked(self, index: int) -> None:
        """真实起播即持久化进度（GUI 语义：位置反映到达过的章节/句）。"""
        if not getattr(self, "_store", None) or not self.book_id:
            return
        try:
            self._store.update_position(self.book_id, self.chapter_index, index)
        except Exception:
            pass

    def ack_chunk_ended(self, index: int) -> None:
        with self._lock:
            if not self.is_playing or self.is_paused:
                return
            if index != self.chunk_index:
                return  # 陈旧结束事件（seek/stop 后）
            next_index = index + 1
            if next_index >= len(self.chunks):
                self._on_playback_complete_locked()
                return
            self._begin_chunk(next_index)

    def ack_audio_error(self, index: int, message: str = "") -> None:
        """浏览器播放失败（非合成失败）：按单次错误语义收尾。"""
        with self._lock:
            if not self.is_playing or self.is_paused:
                return
            self._fail_playback(message or f"音频播放失败（第 {index + 1} 句）")

    # ── 快照 ─────────────────────────────────────────────────────
    def snapshot(self) -> PlaybackSnapshot:
        with self._lock:
            return PlaybackSnapshot(
                loaded=bool(self.book_id),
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

    def audio_path(self, index: int) -> str | None:
        """就绪 chunk 的音频路径；未就绪/越界返回 None（端点转 404 pending）。"""
        with self._lock:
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

        self._ensure_preload(chunk_index)
        self._begin_chunk(chunk_index)
        self._emit_state()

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

    def _on_chunk_ready(self, index: int) -> None:
        with self._lock:
            if not self.is_playing or self.is_paused:
                return
            if self._waiting_start is not None and index == self._waiting_start:
                self._begin_chunk(index)
                return
            # 非目标 chunk：仅广播 ready，客户端自行缓存
            self._emit("ready", {"index": index})

    def _on_chunk_failed(self, index: int) -> None:
        with self._lock:
            if not self.is_playing or self.is_paused:
                return
            if self._waiting_start != index:
                return
            chunk = self.chunks[index]
            if chunk.failed:
                self._waiting_start = None
                self._fail_playback(self._failure_message(index, chunk))

    def _on_playback_complete_locked(self) -> None:
        self.stop_locked()
        self._emit("playback_finished", None)

    def stop_locked(self) -> None:
        """清空播放态 + 取消预载（调用方须持锁）。"""
        self._cancel_preload()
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
        self._cancel_event = threading.Event()

        def target():
            from server.preloader import synthesize_range

            synthesize_range(
                self.chunks,
                from_index,
                self._cache_manager,
                self._driver_manager,
                self._default_driver_id,
                speed=self.speed,
                on_ready=self._on_chunk_ready,
                on_failed=self._on_chunk_failed,
                is_cancelled=self._cancel_event.is_set,
                inter_chunk_sleep=0.0,
                read_duration=None,
            )

        self._preload_thread = threading.Thread(target=target, daemon=True)
        self._preload_thread.start()

    def _cancel_preload(self) -> None:
        self._cancel_event.set()
        thread = self._preload_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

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
        self._emit("state_changed", {"playing": self.is_playing, "paused": self.is_paused})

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
        url = (
            f"/api/audio/books/{self.book_id}/chapters/{self.chapter_index}"
            f"/chunks/{chunk.index}"
        )
        self._emit("play", {"index": chunk.index, "url": url, "rate": self.speed})
