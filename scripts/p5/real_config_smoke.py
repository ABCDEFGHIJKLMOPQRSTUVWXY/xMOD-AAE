# -*- coding: utf-8 -*-
"""P5-05 补充冒烟：用用户现有配置做 MiMo TTS 与云端 LLM 的真实调用。

安全边界：

- 以只读方式读取真实 `store.db` 的 settings 表（只取 llm_mode/endpoint/model 与音色名）；
- 通过 `secret_store.get_secret()` 在进程内取 key，**不打印、不写盘、不复制 secrets.json**；
- 产物写到临时目录，结果 JSON 只记录布尔值、大小、时长与截断后的状态信息。

用法::

    python scripts/p5/real_config_smoke.py --out dist/smoke/real-config-smoke.json
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))


def _real_settings() -> dict[str, str]:
    import config

    db = Path(config.get_app_data_dir()) / "store.db"
    uri = "file:" + str(db).replace("\\", "/") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return {
            row[0]: row[1]
            for row in conn.execute("SELECT key, value FROM settings")
        }
    finally:
        conn.close()


def mimo_smoke(settings: dict[str, str]) -> dict[str, Any]:
    import secret_store
    from tts_engine.audio_result import read_duration_ms
    from tts_engine.drivers.mimo_driver import MiMoTTSDriver

    key = secret_store.get_secret("mimo_api_key", "")
    result: dict[str, Any] = {"keyPresent": bool(key)}
    if not key:
        result["ok"] = False
        result["error"] = "未找到 mimo_api_key（keyring/secrets.json 都没有）"
        return result

    driver = MiMoTTSDriver(lambda name, default="": secret_store.get_secret(name, default))
    voices = [item.get("name") for item in driver.get_voices() if item.get("name")]
    voice = ""
    if settings.get("narrator_driver") == "mimo" and settings.get("narrator_voice") in voices:
        voice = settings["narrator_voice"]
    if not voice:
        voice = driver.get_default_narrator_voice()
    result["voice"] = voice
    result["voices"] = len(voices)

    workdir = Path(tempfile.mkdtemp(prefix="xmod-mimo-smoke-"))
    out = workdir / "mimo.wav"
    started = time.perf_counter()
    try:
        ok = driver.synthesize("这是一次 MiMo 语音冒烟测试。", voice, str(out), retries=1)
        result["ok"] = bool(ok) and out.is_file() and out.stat().st_size > 1000
        result["elapsedSeconds"] = round(time.perf_counter() - started, 2)
        if out.is_file():
            result["bytes"] = out.stat().st_size
            try:
                result["durationMs"] = round(read_duration_ms(str(out)), 1)
            except Exception:  # noqa: BLE001
                result["durationMs"] = None
        if not result["ok"]:
            result["error"] = "synthesize 返回失败或产物过小"
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        for item in workdir.glob("*"):
            item.unlink(missing_ok=True)
        workdir.rmdir()
    result["format"] = "wav"
    return result


def llm_smoke(settings: dict[str, str]) -> dict[str, Any]:
    import httpx
    import secret_store

    mode = settings.get("llm_mode", "ollama")
    endpoint = settings.get("llm_endpoint", "")
    model = settings.get("llm_model", "")
    key = secret_store.get_secret("llm_api_key", "")
    result: dict[str, Any] = {
        "mode": mode,
        "endpointConfigured": bool(endpoint),
        "model": model,
        "keyPresent": bool(key),
    }
    if mode != "cloud":
        result["ok"] = False
        result["skipped"] = "当前配置不是云端模式，本地 Ollama 已在 real_smoke 中通过"
        return result
    if not endpoint or not key:
        result["ok"] = False
        result["error"] = "云端模式缺端点或密钥"
        return result
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0)) as client:
            response = client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model or "gpt-4o-mini",
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                },
            )
        result["ok"] = response.status_code == 200
        result["status"] = response.status_code
        result["elapsedSeconds"] = round(time.perf_counter() - started, 2)
        if response.status_code != 200:
            result["error"] = response.text[:200].replace(key, "***")
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return result


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用现有配置做 MiMo/云端 LLM 冒烟")
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "smoke" / "real-config-smoke.json"))
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = _real_settings()
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": {
            "llm_mode": settings.get("llm_mode", ""),
            "llm_model": settings.get("llm_model", ""),
            "endpointHost": settings.get("llm_endpoint", "").split("/")[2]
            if "://" in settings.get("llm_endpoint", "")
            else "",
            "narrator_driver": settings.get("narrator_driver", ""),
        },
        "mimo": mimo_smoke(settings),
        "llm": llm_smoke(settings),
    }
    payload["ok"] = bool(payload["mimo"].get("ok")) or bool(payload["llm"].get("ok"))
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
