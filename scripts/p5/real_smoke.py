# -*- coding: utf-8 -*-
"""P5-05：真实 LLM（Ollama）与真实 TTS（Edge）冒烟。

不读、不写用户凭据：临时数据目录 + 本地 Ollama + Edge 免费音色。
流程：起服务 → 配 Ollama → 导入样例书 → 启动分析 → 轮询完成 → 章节/角色
→ 试听（真实 Edge 合成）→ 取音频字节。结果写 JSON。

    python scripts/p5/real_smoke.py --out dist/smoke/real-smoke.json
    python scripts/p5/real_smoke.py --serve-only --port 8790   # 留服务给浏览器用
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE = REPO_ROOT / "web" / "e2e" / "fixtures" / "sample_book.txt"


def _free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _server_env(data_dir: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["XMOD_AAE_NO_INSTANCE_LOCK"] = "1"
    return env


def _wait(client, path: str, predicate, timeout: float, interval: float = 1.0) -> Any:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get(path).json()
        if predicate(last):
            return last
        time.sleep(interval)
    raise TimeoutError(f"{path} 未在 {timeout}s 内达到预期：{last}")


def run(port: int = 0, analysis_timeout: float = 600.0, out: Path | None = None) -> dict[str, Any]:
    import httpx

    port = port or _free_port()
    token = "smoke-" + os.urandom(6).hex()
    base = f"http://127.0.0.1:{port}"
    workdir = Path(tempfile.mkdtemp(prefix="xmod-p5-smoke-"))
    data_dir = workdir / "data"
    data_dir.mkdir()
    env = _server_env(data_dir)
    log_path = workdir / "server.log"
    log = open(log_path, "w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "xmod_aae", "--no-browser", "--port", str(port),
         "--token", token, "--data-dir", str(data_dir)],
        cwd=str(REPO_ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    result: dict[str, Any] = {"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "dataDir": str(data_dir), "log": str(log_path), "base": base,
                              "token": token, "steps": {}, "ok": False}
    client = httpx.Client(base_url=base, timeout=30.0, headers={"X-Auth-Token": token})
    try:
        _wait(client, "/api/health", lambda body: body.get("status") == "ok", 60)
        result["steps"]["service"] = "ok"

        settings = {
            "llm_mode": "ollama",
            "llm_endpoint": "http://127.0.0.1:11434",
            "llm_model": "qwen2.5:7b-instruct",
            "tts_driver": "edge-tts",
            "narrator_driver": "edge-tts",
        }
        patched = client.put("/api/settings", json={"settings": settings}).json()
        result["steps"]["settings"] = {
            "applied": sorted(patched.get("applied", [])),
            "rejected": patched.get("rejected", []),
        }

        with SAMPLE.open("rb") as handle:
            imported = client.post(
                "/api/books/import",
                files={"file": (SAMPLE.name, handle, "text/plain")},
            ).json()
        book_id = imported["id"]
        result["steps"]["import"] = {"bookId": book_id, "title": imported.get("title")}

        started = client.post("/api/analysis/start", json={"bookId": book_id}).json()
        result["steps"]["analysisStart"] = started
        status = _wait(
            client, "/api/analysis/status",
            lambda body: body.get("phase") in {"completed", "partial", "failed", "cancelled"},
            analysis_timeout, interval=2.0,
        )
        result["steps"]["analysisFinal"] = {
            "phase": status.get("phase"), "resultCount": status.get("resultCount"),
            "message": status.get("message", ""),
        }

        chapters = client.get(f"/api/books/{book_id}/chapters").json()
        chapter_list = chapters.get("chapters", [])
        result["steps"]["chapters"] = len(chapter_list)
        speakers = 0
        segments = 0
        if chapter_list:
            view = client.get(f"/api/books/{book_id}/chapters/0").json()
            for paragraph in view.get("paragraphs", []):
                for segment in paragraph.get("segments", []):
                    segments += 1
                    if segment.get("speaker") or segment.get("speakerId"):
                        speakers += 1
            result["steps"]["chapter0"] = {"paragraphs": len(view.get("paragraphs", [])),
                                           "segments": segments, "withSpeaker": speakers}

        preview = client.post(
            "/api/audio/preview",
            json={"text": "这是发布候选的真实语音冒烟测试。",
                  "voiceId": "zh-CN-XiaoxiaoNeural", "driver": "edge-tts"},
        ).json()
        audio = client.get(preview["url"])
        result["steps"]["preview"] = {
            "chunkId": preview.get("chunkId"), "format": preview.get("format"),
            "durationMs": preview.get("durationMs"), "cached": preview.get("cached"),
            "status": audio.status_code, "bytes": len(audio.content),
            "contentType": audio.headers.get("content-type"),
        }
        result["ok"] = (
            result["steps"].get("analysisFinal", {}).get("phase") in {"completed", "partial"}
            and segments > 0
            and speakers > 0
            and audio.status_code == 200
            and len(audio.content) > 1000
        )
    except Exception as exc:  # noqa: BLE001 - 冒烟失败要留下现场，不是直接崩
        result["error"] = repr(exc)
        result["traceback"] = traceback.format_exc()[-2500:]
    finally:
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        client.close()
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()
    return result


def serve_only(port: int) -> int:
    port = port or _free_port()
    token = "smoke-" + os.urandom(6).hex()
    workdir = Path(tempfile.mkdtemp(prefix="xmod-p5-browser-"))
    data_dir = workdir / "data"
    data_dir.mkdir()
    print(json.dumps({"base": f"http://127.0.0.1:{port}", "token": token,
                      "url": f"http://127.0.0.1:{port}/?token={token}",
                      "dataDir": str(data_dir)}, ensure_ascii=False), flush=True)
    env = _server_env(data_dir)
    os.chdir(REPO_ROOT)
    os.execve(sys.executable, [sys.executable, "-m", "xmod_aae", "--no-browser",
                               "--port", str(port), "--token", token,
                               "--data-dir", str(data_dir)], env)
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-05 真实 LLM/TTS 冒烟")
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "smoke" / "real-smoke.json"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--serve-only", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.serve_only:
        return serve_only(args.port)
    result = run(port=args.port, analysis_timeout=args.timeout, out=Path(args.out))
    print(json.dumps({"ok": result["ok"], "report": args.out,
                      "steps": {k: v for k, v in result["steps"].items()
                                if k in {"analysisFinal", "chapter0", "preview"}}},
                     ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
