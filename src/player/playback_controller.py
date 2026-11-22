import pygame
import pygame.mixer
from PyQt6.QtCore import QObject, pyqtSignal, QTimer

from player.audio_player import AudioPlayer
from player.chunk_queue import ChunkQueue
from tts_engine.segment_builder import ChunkInfo

# Custom event type for pygame music end (pygame.MUSIC_DONE removed in pygame 2.x)
_MUSIC_END_EVENT = pygame.USEREVENT + 1

_WAIT_POLL_MS = 250


class PlaybackController(QObject):
    chunk_changed = pyqtSignal(int, int)
    state_changed = pyqtSignal(bool, bool)
    chapter_changed = pyqtSignal(int, int)
    progress_updated = pyqtSignal(int, int)
    playback_finished = pyqtSignal()
    playback_error = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.book_id: str = ""
        self.chapter_index: int = 0
        self.chunk_index: int = 0
        self.is_playing: bool = False
        self.is_paused: bool = False
        self.speed: float = 1.0
        self.volume: float = 0.8
        self.chunks: list[ChunkInfo] = []
        self.voice_map: dict[str, str] = {}
        self._total_chapters: int = 0

        self._audio_player = AudioPlayer()
        self._chunk_queue = ChunkQueue()
        self._cache_manager = None
        self._driver_manager = None
        self._default_driver_id: str = "edge-tts"

        # Chunk we want to play but that is not synthesised yet.  A poll timer
        # (plus the queue's chunk_ready/chunk_failed signals) picks it up the
        # moment the audio file becomes available instead of blocking the GUI.
        self._waiting_start: int | None = None
        self._error_emitted = False

        pygame.mixer.music.set_endevent(_MUSIC_END_EVENT)

        self._pygame_timer = QTimer(self)
        self._pygame_timer.timeout.connect(self._poll_pygame_events)
        self._pygame_timer.setInterval(100)

        self._wait_timer = QTimer(self)
        self._wait_timer.timeout.connect(self._on_wait_tick)
        self._wait_timer.setInterval(_WAIT_POLL_MS)

        self._chunk_queue.chunk_ready.connect(self._on_chunk_ready)
        self._chunk_queue.chunk_failed.connect(self._on_chunk_failed)

    def configure(self, cache_manager, driver_manager, default_driver_id: str = "edge-tts"):
        self._cache_manager = cache_manager
        self._driver_manager = driver_manager
        self._default_driver_id = default_driver_id

    def load_chapter(self, chapter_index: int, chapter_text: str,
                     voice_map: dict[str, str], paragraph_dialogue_segments: list,
                     total_chapters: int = 1,
                     voice_meta: dict[str, dict] | None = None):
        self.stop()
        self.chapter_index = chapter_index
        self.voice_map = voice_map
        self._voice_meta = voice_meta or {}
        self._total_chapters = total_chapters
        self.chunks = []

        from tts_engine.segment_builder import build
        char_offset = 0
        for para_segments in paragraph_dialogue_segments:
            para_chunks = build(para_segments, voice_map, char_offset)
            self.chunks.extend(para_chunks)
            if para_chunks:
                char_offset = para_chunks[-1].char_end + 1  # +1 与展示文本中的段落间 \\n 对齐

        self._attach_chunk_voice_meta()
        self.chunk_index = 0
        self.chapter_changed.emit(chapter_index, total_chapters)

    def _attach_chunk_voice_meta(self):
        """Copy driver id / voice params from the voice map onto each chunk.

        Each chunk carries its speaker (set in segment_builder.build), so the
        params are looked up per speaker rather than per voice_id. This keeps
        per-character voicedesign intact even when several speakers share the
        same voice id (e.g. MiMo's single built-in voice).
        """
        for chunk in self.chunks:
            meta = self._voice_meta.get(chunk.speaker) or {}
            chunk.driver_id = meta.get("driver", "") or self._default_driver_id
            chunk.voice_params = meta.get("voice_params") or None

    # ── 播放控制 ────────────────────────────────────────────────────

    def play(self):
        if not self.chunks:
            return

        if self.is_paused:
            self._audio_player.unpause()
            self.is_paused = False
            self.is_playing = True
            self._pygame_timer.start()
            self.state_changed.emit(True, False)
            # A chunk we were waiting for may have become ready while paused.
            if self._waiting_start is not None:
                self._begin_chunk(self._waiting_start)
            return

        if self.is_playing:
            return

        self._start_playback(self.chunk_index)

    def pause(self):
        if self.is_playing and not self.is_paused:
            self._audio_player.pause()
            self.is_paused = True
            self._pygame_timer.stop()
            self._stop_wait_timer()
            self.state_changed.emit(True, True)

    def stop(self):
        self._pygame_timer.stop()
        self._stop_wait_timer()
        self._waiting_start = None
        self._chunk_queue.cancel()
        self._audio_player.stop()
        self._clear_music_end_events()
        self.is_playing = False
        self.is_paused = False
        self.state_changed.emit(False, False)

    def next_chunk(self):
        if self.chunk_index + 1 < len(self.chunks):
            self.stop()
            self.chunk_index += 1
            self._start_playback(self.chunk_index)

    def prev_chunk(self):
        if self.chunk_index > 0:
            self.stop()
            self.chunk_index -= 1
            self._start_playback(self.chunk_index)

    def seek_to_chunk(self, chunk_index: int):
        if 0 <= chunk_index < len(self.chunks):
            self.stop()
            self.chunk_index = chunk_index
            self._start_playback(chunk_index)

    def set_speed(self, speed: float):
        if not self.is_playing:
            self.speed = speed

    def set_volume(self, volume: float):
        self.volume = volume
        self._audio_player.set_volume(volume)

    # ── 播放引擎内部 ────────────────────────────────────────────────

    def _start_playback(self, chunk_index: int):
        """(Re)start playback from ``chunk_index`` as a user action.

        Explicit user actions may retry chunks that failed in a previous
        attempt, so the failed flags and the one-shot error guard are reset.
        """
        for chunk in self.chunks:
            chunk.failed = False
        self._error_emitted = False
        self._waiting_start = None
        self._stop_wait_timer()
        self._clear_music_end_events()

        self._audio_player.set_chunks(self.chunks)
        self.is_playing = True
        self.is_paused = False

        self._restart_queue(chunk_index)
        self._begin_chunk(chunk_index)

        self._pygame_timer.start()
        self.progress_updated.emit(chunk_index, len(self.chunks))
        self.state_changed.emit(True, False)

    def _begin_chunk(self, chunk_index: int) -> bool:
        """Try to start chunk ``chunk_index``.

        If the chunk is ready it starts immediately (and emits the highlight /
        progress signals). Otherwise the controller registers it as the
        ``_waiting_start`` target and lets the poll timer / queue signals start
        it the moment the audio file exists. A permanently failed chunk stops
        playback with an explicit error instead of silent silence.
        """
        if self._audio_player.play_chunk(chunk_index):
            self.chunk_index = chunk_index
            self._waiting_start = None
            self._stop_wait_timer()
            chunk = self.chunks[chunk_index]
            self.chunk_changed.emit(chunk.char_start, chunk.char_end)
            self.progress_updated.emit(chunk_index, len(self.chunks))
            return True

        chunk = self.chunks[chunk_index]
        if chunk.failed:
            self._waiting_start = None
            self._stop_wait_timer()
            self._fail_playback(self._failure_message(chunk_index, chunk))
            return False

        # Not synthesised yet: remember where to continue and poll for it.
        self.chunk_index = chunk_index
        self._waiting_start = chunk_index
        self._start_wait_timer()
        return False

    def _restart_queue(self, start_index: int):
        """Restart the preload thread from ``start_index`` when it is idle.

        A running thread is only cancelled (never restarted while running);
        the poll timer restarts it once it has stopped, which also covers
        chunks that lie beyond an already-finished preload window.
        """
        queue = self._chunk_queue
        if queue.isRunning():
            queue.cancel()
            return
        if self._driver_manager is None:
            return
        queue.configure(
            self.chunks, start_index, self.speed,
            self._cache_manager, self._driver_manager, self._default_driver_id
        )
        queue.start()

    def _on_wait_tick(self):
        """Poll timer driving the 'waiting for synthesis' state."""
        if not self.is_playing or self.is_paused:
            return

        index = self._waiting_start
        if index is None:
            self._stop_wait_timer()
            return
        if index < 0 or index >= len(self.chunks):
            self._stop_wait_timer()
            return

        # Try to start it now; _begin_chunk stops waiting on success and
        # raises the error itself when the chunk turned out to be failed.
        if self._begin_chunk(index):
            return
        if self._waiting_start != index:
            return  # failure path already handled (stopped + error)

        # Chunk still synthesising: make sure a preload thread is (or will
        # be) running for it.
        if not self._chunk_queue.isRunning():
            self._restart_queue(index)

    def _poll_pygame_events(self):
        for event in pygame.event.get():
            if event.type == _MUSIC_END_EVENT:
                self._on_music_finished()

    def _on_music_finished(self):
        if not self.is_playing or self.is_paused:
            return

        next_index = self.chunk_index + 1
        if next_index >= len(self.chunks):
            self._on_playback_complete()
            return

        self._begin_chunk(next_index)

    def _on_playback_complete(self):
        self.stop()
        self.playback_finished.emit()

    def _on_chunk_ready(self, chunk_index: int):
        """A chunk finished synthesising in the background."""
        if not self.is_playing or self.is_paused:
            return
        if self._waiting_start is not None and chunk_index == self._waiting_start:
            self._begin_chunk(chunk_index)

    def _on_chunk_failed(self, chunk_index: int):
        """A chunk could not be synthesised (after driver retries)."""
        if not self.is_playing or self.is_paused:
            return
        if self._waiting_start != chunk_index:
            return
        chunk = self.chunks[chunk_index]
        if chunk.failed:
            self._waiting_start = None
            self._stop_wait_timer()
            self._fail_playback(self._failure_message(chunk_index, chunk))

    def _fail_playback(self, message: str):
        if self._error_emitted:
            return
        self._error_emitted = True
        self.stop()
        self.playback_error.emit(message)

    @staticmethod
    def _failure_message(chunk_index: int, chunk: ChunkInfo) -> str:
        snippet = (chunk.text or "").strip()[:30]
        return (
            f"音频合成失败（第 {chunk_index + 1} 句：{snippet}…）。"
            "请检查 TTS 引擎设置与网络后重新播放。"
        )

    @staticmethod
    def _clear_music_end_events():
        """Drop stale MUSIC_END events after stop/seek so a previous chunk's
        end event can never auto-advance a newly started playback."""
        try:
            pygame.event.clear(_MUSIC_END_EVENT)
        except Exception:
            pass

    # ── 小工具 ──────────────────────────────────────────────────────

    def _start_wait_timer(self):
        if not self._wait_timer.isActive():
            self._wait_timer.start()

    def _stop_wait_timer(self):
        if self._wait_timer.isActive():
            self._wait_timer.stop()
