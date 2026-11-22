from PyQt6.QtCore import QThread, pyqtSignal
import os


class ChunkQueue(QThread):
    chunk_ready = pyqtSignal(int)
    chunk_failed = pyqtSignal(int)
    finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chunks: list = []
        self._start_index: int = 0
        self._speed: float = 1.0
        self._cancelled: bool = False
        self._cache_manager = None
        self._driver_manager = None
        self._default_driver_id: str = "edge-tts"
        self._preload_count: int = 5

    def configure(self, chunks: list, start_index: int, speed: float,
                  cache_manager, driver_manager, default_driver_id: str = "edge-tts",
                  preload_count: int = 5):
        self._chunks = chunks
        self._start_index = start_index
        self._speed = speed
        self._cache_manager = cache_manager
        self._driver_manager = driver_manager
        self._default_driver_id = default_driver_id
        self._preload_count = preload_count
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        # 复用共享合成核心（tts_engine.preloader.synthesize_range），避免
        # Web 无头预载与桌面 Qt 双份语义漂移；行为与历史实现逐行等价。
        from tts_engine.preloader import synthesize_range

        synthesize_range(
            self._chunks,
            self._start_index,
            self._cache_manager,
            self._driver_manager,
            self._default_driver_id,
            speed=self._speed,
            preload_count=self._preload_count,
            on_ready=self.chunk_ready.emit,
            on_failed=self.chunk_failed.emit,
            is_cancelled=lambda: self._cancelled,
            inter_chunk_sleep=0.15,
            read_duration=self._read_duration,
        )

    @staticmethod
    def _read_duration(path: str) -> float:
        """Read audio duration in seconds, dispatching by file extension."""
        ext = os.path.splitext(path)[1].lower()
        if ext == ".wav":
            from mutagen.wave import WAVE
            return float(WAVE(path).info.length)
        from mutagen.mp3 import MP3
        return float(MP3(path).info.length)
