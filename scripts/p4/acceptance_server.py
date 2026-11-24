# -*- coding: utf-8 -*-
"""P4-08 验收服务：隔离数据目录 + 固定 token + 可选假 TTS/假 LLM。

假 TTS 写真实可播放 WAV（tests/fixtures/doubles.py），假 LLM 由 --fake-llm-delay
控制每步耗时，用于确定性验收取消/继续/章末推进；两者都只在验收脚本里启用。

用法：
  python scripts/p4/acceptance_server.py --port 8767 --token p4accept --fake-tts --fake-llm-delay 0.3
"""
from __future__ import annotations

import argparse
import os
import sys
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))


def _register_fake_tts(seconds: float) -> None:
    from tests.fixtures.doubles import FakeTTSDriver
    from tts_engine.drivers.manager import DriverManager

    original = DriverManager.__init__

    def patched(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.register(FakeTTSDriver(seconds=seconds))

    DriverManager.__init__ = patched


def _patch_fake_llm(delay: float) -> None:
    from character_engine.llm_analyzer import CharacterProfile
    from services import analysis_service as module

    class FakeAnalysisService:
        last_run_summary: dict = {}

        def __init__(self, *args, **kwargs) -> None:
            self.last_run_summary = {}

        @classmethod
        def build(cls, store, repo, settings=None):
            return cls()

        def _profiles(self):
            return [
                CharacterProfile(name='李昭', gender='男', age_group='青年', role_type='主角'),
                CharacterProfile(name='老人', gender='男', age_group='老年', role_type='配角'),
            ]

        def _run(self, cancel_event, progress_cb, label):
            total = 6
            for index in range(1, total + 1):
                if cancel_event is not None and cancel_event.is_set():
                    break
                if progress_cb:
                    progress_cb(index, total, f'{label} {index}/{total}')
                time.sleep(delay)

        def analyze_book(self, book_id, progress_cb=None, cancel_event=None, job_context=None):
            self._run(cancel_event, progress_cb, '假分析')
            self.last_run_summary = {'partial': False, 'processed': 6, 'reused': 0}
            return self._profiles(), []

        def reanalyze_range(self, book_id, segment_ids=None, progress_cb=None, cancel_event=None, job_context=None):
            self._run(cancel_event, progress_cb, '假重分析')
            self.last_run_summary = {'partial': False, 'processed': 6, 'reused': 0}
            return list(segment_ids or [])

        def get_profiles(self, book_id):
            return self._profiles()

    module.AnalysisService = FakeAnalysisService


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="xMOD-AAE P4 acceptance server")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--token", default="p4accept")
    parser.add_argument("--data-dir", default=os.path.join(_REPO_ROOT, ".tmp-p4-accept"))
    parser.add_argument("--fake-tts", action="store_true")
    parser.add_argument("--fake-tts-seconds", type=float, default=0.25)
    parser.add_argument("--fake-llm-delay", type=float, default=0.0)
    args = parser.parse_args(argv)

    data_dir = os.path.abspath(args.data_dir)
    os.makedirs(data_dir, exist_ok=True)
    os.environ["XMOD_AAE_DATA_DIR"] = data_dir

    if args.fake_tts:
        _register_fake_tts(args.fake_tts_seconds)
    if args.fake_llm_delay > 0:
        _patch_fake_llm(args.fake_llm_delay)

    from character_engine.character_store import CharacterStore

    seed_store = CharacterStore(os.path.join(data_dir, 'store.db'))
    seed_store.init_db()
    if args.fake_tts:
        seed_store.set_setting('tts_driver', 'fake-tts')
        seed_store.set_setting('narrator_driver', 'fake-tts')
        seed_store.set_setting('narrator_voice', 'fake-voice')
    seed_store.close()

    import uvicorn

    from src.server.app import create_app
    from src.server.config import ServerConfig, set_config

    cfg = ServerConfig(
        host="127.0.0.1",
        port=args.port,
        token=args.token,
        open_browser=False,
        data_dir=data_dir,
    )
    set_config(cfg)
    app = create_app(cfg)
    print(
        f'P4 acceptance server: http://127.0.0.1:{args.port}/?token={args.token} data={data_dir}',
        file=sys.stderr,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
