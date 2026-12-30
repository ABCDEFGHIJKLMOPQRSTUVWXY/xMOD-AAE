# -*- coding: utf-8 -*-
"""P0 批次 B：MiMo TTS 真实链路 PoC（对应 docs/design/TTS_STUDIO_SOLUTION.md §12.2）。

实验（全部真实调用 MiMo，结果带缓存避免重复计费）：
- P1 角色音色：voicedesign 同描述×5 vs 用其样本的 voiceclone×5
- P2 情绪可感：预设音色 5 情绪×3 次
- P3 行内标签：5 个标签×3 次 + 中性基线
- P4 语速：指令 0.8/1.0/1.25 vs 本地 atempo 0.8/1.25
- P5 半音偏移：±2/±4 半音 rubberband，formant=preserved / shifted（本地后处理，
  仅 1 次 MiMo 基线调用）
- P6 稳定性/成本：30 句（5–60 字）耗时/失败/格式统计

用法（仓库根目录，venv python）::

    .venv\\Scripts\\python.exe scripts\\studio\\poc_mimo_tts.py
    .venv\\Scripts\\python.exe scripts\\studio\\poc_mimo_tts.py --only P1,P5
    .venv\\Scripts\\python.exe scripts\\studio\\poc_mimo_tts.py --no-cache

凭据：从应用设置读取 ``mimo_api_key``（secret_store，不落日志/输出）。
样本：``dist/studio-poc/samples``（gitignored，供人工听测）；
缓存：``dist/studio-poc/cache``（按请求指纹复用，重跑不重复调用）。
结果：``docs/reports/studio/P0_MIMO_POC.json``。
"""
from __future__ import annotations

import argparse
import array
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time
import wave
from datetime import datetime, timezone
from typing import Any

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _REPO_ROOT)
sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))

from studio.errors import StudioError  # noqa: E402
from studio.params import (  # noqa: E402
    MIMO_MODEL_PRESET,
    MIMO_MODEL_VOICECLONE,
    MIMO_MODEL_VOICEDESIGN,
    StudioLineParams,
    build_assistant_text,
    build_user_content,
    mimo_model_for,
    normalize_params,
)
from studio.pitch_shift import pitch_ratio, wav_duration_ms  # noqa: E402
from studio.tts_client import MiMoStudioClient, audio_data_uri  # noqa: E402

DEFAULT_JSON = os.path.join(_REPO_ROOT, "docs", "reports", "studio", "P0_MIMO_POC.json")
DEFAULT_SAMPLES = os.path.join(_REPO_ROOT, "dist", "studio-poc", "samples")
DEFAULT_CACHE = os.path.join(_REPO_ROOT, "dist", "studio-poc", "cache")

ROLE_PRESET = {
    "id": "poc-preset",
    "voice_mode": "preset",
    "voice_id": "冰糖",
    "voice_description": "",
    "sample_hash": "",
}


def _role_design(description: str) -> dict[str, str]:
    return {
        "id": "poc-design",
        "voice_mode": "voicedesign",
        "voice_id": "",
        "voice_description": description,
        "sample_hash": "",
    }


def _role_clone(sample_hash: str) -> dict[str, str]:
    return {
        "id": "poc-clone",
        "voice_mode": "voiceclone",
        "voice_id": "",
        "voice_description": "",
        "sample_hash": sample_hash,
    }


def make_params(
    *,
    tags: list[str] | None = None,
    intensity: float = 1.0,
    text: str = "",
    rate: float = 1.0,
    inline: list[dict[str, Any]] | None = None,
) -> StudioLineParams:
    return normalize_params(
        {
            "emotion": {"tags": tags or [], "intensity": intensity, "text": text},
            "rate": rate,
            "inlineTags": inline or [],
        }
    )


def build_call(
    role: dict[str, str],
    params: StudioLineParams,
    text: str,
    *,
    audio_voice: str | None = None,
) -> dict[str, Any]:
    """按 Studio 实际渲染口径构造一次 MiMo 请求（model/user/assistant/audio.voice）。"""
    mode = role["voice_mode"]
    model = mimo_model_for(mode)
    assistant = build_assistant_text(text, params)
    user = build_user_content(role, params)
    if mode == "preset":
        voice = role["voice_id"]
    elif mode == "voiceclone":
        voice = audio_voice or ""
    else:
        voice = None
    return {
        "model": model,
        "user_content": user,
        "assistant_content": assistant,
        "audio_voice": voice,
    }


# ── WAV 统计 ────────────────────────────────────────────────────
def wav_stats(path: str) -> dict[str, Any]:
    with wave.open(path, "rb") as reader:
        channels = reader.getnchannels()
        sampwidth = reader.getsampwidth()
        rate = reader.getframerate()
        frames = reader.getnframes()
    duration_ms = int(round(frames * 1000.0 / rate)) if rate > 0 else 0
    return {
        "channels": channels,
        "sampwidth": sampwidth,
        "sample_rate": rate,
        "frames": frames,
        "duration_ms": duration_ms,
        "bytes": os.path.getsize(path),
    }


def f0_series(path: str, fmin: float = 70.0, fmax: float = 400.0) -> list[float | None]:
    """逐帧基频（YIN 的累积均值归一化差分），仅用于客观对拍。"""
    with wave.open(path, "rb") as reader:
        channels = reader.getnchannels()
        sampwidth = reader.getsampwidth()
        rate = reader.getframerate()
        raw = reader.readframes(reader.getnframes())
    if sampwidth != 2 or rate <= 0:
        return []
    samples = array.array("h")
    samples.frombytes(raw)
    if channels > 1:
        samples = samples[::channels]
    step = max(1, rate // 8000)
    ds = samples[::step].tolist()
    dsr = rate / step
    frame = int(0.04 * dsr)
    hop = int(0.02 * dsr)
    if len(ds) < frame:
        return []
    lag_min = max(2, int(dsr / fmax))
    lag_max = min(frame - 2, int(dsr / fmin))
    window = frame - lag_max
    if window < 32:
        return []
    windows: list[tuple[float, list[int]]] = []
    for start in range(0, len(ds) - frame + 1, hop):
        seg = ds[start : start + frame]
        mean = sum(seg) / frame
        seg0 = [value - mean for value in seg]
        energy = sum(value * value for value in seg0)
        windows.append((energy, seg0))
    if not windows:
        return []
    peak = max(item[0] for item in windows)
    if peak <= 0:
        return []
    threshold = peak * 0.08
    series: list[float | None] = []
    for energy, seg0 in windows:
        if energy < threshold:
            series.append(None)
            continue
        diff = [0.0] * (lag_max + 1)
        for lag in range(1, lag_max + 1):
            acc = 0.0
            for index in range(window):
                delta = seg0[index] - seg0[index + lag]
                acc += delta * delta
            diff[lag] = acc
        cmnd = [1.0] * (lag_max + 1)
        running = 0.0
        for lag in range(1, lag_max + 1):
            running += diff[lag]
            cmnd[lag] = diff[lag] * lag / running if running > 0 else 1.0
        tau: int | None = None
        for candidate in range(lag_min, lag_max - 1):
            if cmnd[candidate] < 0.2:
                refined_tau = candidate
                while refined_tau + 1 < lag_max and cmnd[refined_tau + 1] < cmnd[refined_tau]:
                    refined_tau += 1
                tau = refined_tau
                break
        if tau is None:
            tau = min(range(lag_min, lag_max + 1), key=lambda lag: cmnd[lag])
            if cmnd[tau] > 0.35:
                series.append(None)
                continue
        refined = float(tau)
        if lag_min < tau < lag_max:
            denom = diff[tau - 1] - 2.0 * diff[tau] + diff[tau + 1]
            if abs(denom) > 1e-9:
                refined = tau + 0.5 * (diff[tau - 1] - diff[tau + 1]) / denom
        series.append(dsr / refined if refined > 0 else None)
    return series


def estimate_f0_median(path: str, fmin: float = 70.0, fmax: float = 400.0) -> float | None:
    series = [value for value in f0_series(path, fmin, fmax) if value]
    if len(series) < 5:
        return None
    series.sort()
    mid = len(series) // 2
    if len(series) % 2:
        return round(series[mid], 2)
    return round((series[mid - 1] + series[mid]) / 2.0, 2)


def paired_f0_ratio(
    base_series: list[float | None], shifted_series: list[float | None]
) -> tuple[float | None, int]:
    """按帧对齐的 F0 比值中位数（时长不变 → 帧可一一对应）。"""
    ratios: list[float] = []
    for base_value, shifted_value in zip(base_series, shifted_series):
        if not base_value or not shifted_value:
            continue
        ratio = shifted_value / base_value
        if 0.5 < ratio < 2.0:  # 过滤倍频/半频误判
            ratios.append(ratio)
    if len(ratios) < 5:
        return None, len(ratios)
    ratios.sort()
    mid = len(ratios) // 2
    if len(ratios) % 2:
        return round(ratios[mid], 4), len(ratios)
    return round((ratios[mid - 1] + ratios[mid]) / 2.0, 4), len(ratios)


def _cv(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    if mean == 0:
        return None
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return round(math.sqrt(var) / abs(mean), 4)


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(math.ceil(pct / 100.0 * len(ordered))) - 1))
    return round(ordered[index], 3)


# ── 运行器（真实调用 + 缓存 + 样本落盘）────────────────────────
class PocRunner:
    def __init__(
        self,
        client: MiMoStudioClient,
        samples_dir: str,
        cache_dir: str,
        *,
        use_cache: bool = True,
        delay_sec: float = 0.25,
        log=print,
    ) -> None:
        self.client = client
        self.samples_dir = samples_dir
        self.cache_dir = cache_dir
        self.use_cache = use_cache
        self.delay_sec = delay_sec
        self.log = log
        self.real_calls = 0
        self.cached_calls = 0
        self.failures = 0
        os.makedirs(self.samples_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)

    def _cache_key(self, call: dict[str, Any], replicate: int = 0) -> str:
        voice = call.get("audio_voice")
        if voice and str(voice).startswith("data:"):
            voice_id = "data-uri-sha256:" + hashlib.sha256(str(voice).encode("utf-8")).hexdigest()
        else:
            voice_id = str(voice or "")
        payload = {
            "model": call["model"],
            "user": call.get("user_content") or "",
            "assistant": call["assistant_content"],
            "voice": voice_id,
            # 同一请求的重复实验（测稳定性/非确定性）必须真的重复调用：
            # replicate 进缓存键，重跑脚本时仍按「第 N 次重复」复用。
            "replicate": int(replicate),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def run(
        self,
        tag: str,
        name: str,
        call: dict[str, Any],
        *,
        compute_f0: bool = False,
        replicate: int = 0,
    ) -> dict[str, Any]:
        key = self._cache_key(call, replicate)
        cache_entry = os.path.join(self.cache_dir, key)
        wav_path = os.path.join(cache_entry, "response.wav")
        meta_path = os.path.join(cache_entry, "meta.json")
        sample_name = f"{name}.wav"
        sample_path = os.path.join(self.samples_dir, sample_name)
        cached = False
        if self.use_cache and os.path.isfile(wav_path) and os.path.getsize(wav_path) > 0:
            cached = True
        if cached:
            meta = json.loads(open(meta_path, "r", encoding="utf-8").read()) if os.path.isfile(meta_path) else {}
            elapsed = round(float(meta.get("elapsed_sec", 0.0)), 3)
            self.cached_calls += 1
            self.log(f"[cache] {tag}/{name} ({call['model']})")
        else:
            started = time.perf_counter()
            try:
                raw = self.client.synthesize(
                    model=call["model"],
                    user_content=call.get("user_content") or "",
                    assistant_content=call["assistant_content"],
                    audio_voice=call.get("audio_voice"),
                )
            except StudioError as exc:
                self.failures += 1
                self.log(f"[FAIL] {tag}/{name}: {exc.message}")
                return {
                    "name": name,
                    "tag": tag,
                    "error": exc.message,
                    "error_code": exc.code,
                    "model": call["model"],
                }
            elapsed = round(time.perf_counter() - started, 3)
            self.real_calls += 1
            if not (raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"):
                self.failures += 1
                self.log(f"[FAIL] {tag}/{name}: 返回不是 WAV")
                return {
                    "name": name,
                    "tag": tag,
                    "error": "response_not_wav",
                    "error_code": "provider_unavailable",
                    "model": call["model"],
                }
            os.makedirs(cache_entry, exist_ok=True)
            tmp = wav_path + ".tmp"
            with open(tmp, "wb") as handle:
                handle.write(raw)
            os.replace(tmp, wav_path)
            with open(meta_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "elapsed_sec": elapsed,
                        "wav_bytes": len(raw),
                        "model": call["model"],
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    },
                    handle,
                    ensure_ascii=False,
                )
            self.log(f"[ok] {tag}/{name} ({call['model']}) {elapsed:.2f}s {len(raw)}B")
            if self.delay_sec > 0:
                time.sleep(self.delay_sec)
        shutil.copyfile(wav_path, sample_path)
        stats = wav_stats(sample_path)
        result: dict[str, Any] = {
            "name": name,
            "tag": tag,
            "model": call["model"],
            "user_content": call.get("user_content") or "",
            "assistant_content": call["assistant_content"],
            "sample": sample_name,
            "elapsed_sec": elapsed,
            "cached": cached,
            **stats,
        }
        if compute_f0:
            result["f0_median_hz"] = estimate_f0_median(sample_path)
        return result


# ── 实验 ────────────────────────────────────────────────────────
def _summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [run for run in runs if "error" not in run]
    durations = [float(run["duration_ms"]) for run in ok]
    f0s = [run["f0_median_hz"] for run in ok if run.get("f0_median_hz")]
    # 缓存命中的 run 也保留首次真实调用的耗时（meta.json），统计不因缓存丢失。
    elapsed = [float(run["elapsed_sec"]) for run in ok if run.get("elapsed_sec") is not None]
    elapsed_real = [float(run["elapsed_sec"]) for run in ok if not run.get("cached")]
    return {
        "runs": runs,
        "ok": len(ok),
        "failed": len(runs) - len(ok),
        "duration_ms": durations,
        "duration_cv": _cv(durations),
        "f0_median_hz": f0s,
        "f0_cv": _cv(f0s) if f0s else None,
        "elapsed_sec": elapsed,
        "elapsed_sec_real": elapsed_real,
        "samples": [run.get("sample") for run in runs],
    }


P1_DESCRIPTION = "清亮活泼的年轻女声，吐字清晰，语速适中"
P1_TEXT = "阳光照在窗台上，新的一天开始了。你准备好出发了吗？"
P2_TEXT = "他站在门口，看着远处的灯光。"
P2_EMOTIONS = ["平静", "悲伤", "愤怒", "温柔", "耳语"]
P3_TEXT = "他推开门，慢慢走到窗前。"
P3_TAGS = ["（叹气）", "（轻笑）", "（苦笑）", "（语速加快）", "（沉默片刻）"]
P4_TEXT = "大家好，欢迎来到今天的节目。我们一起来看看这周的新闻。"
P4_RATES = [0.8, 1.0, 1.25]
P5_TEXT = "这一刻，他终于明白了所有的事情。"
P5_STEPS = [-4.0, -2.0, 2.0, 4.0]
P5_FORMANTS = ["preserved", "shifted"]
P6_LENGTHS = [
    5, 7, 9, 11, 13, 15, 17, 19, 21, 23,
    25, 27, 29, 31, 33, 35, 37, 39, 41, 43,
    45, 47, 49, 51, 53, 55, 57, 58, 59, 60,
]
P6_BASE_TEXT = (
    "这是一段用于测试语音合成稳定性的中文文本，包含常见的词汇和标点，"
    "长度会按需截取，用来观察不同句子长度下的合成耗时、返回格式和失败情况。"
)


def _p6_sentences() -> list[str]:
    result: list[str] = []
    pool = P6_BASE_TEXT * 4
    for length in P6_LENGTHS:
        piece = pool[: max(1, length - 1)]
        result.append(piece + "。")
    return result


def run_p1(runner: PocRunner) -> dict[str, Any]:
    description = P1_DESCRIPTION
    role_design = _role_design(description)
    params = make_params()
    voicedesign_runs: list[dict[str, Any]] = []
    for index in range(5):
        call = build_call(role_design, params, P1_TEXT)
        voicedesign_runs.append(
            runner.run(
                "P1",
                f"p1_voicedesign_r{index + 1}",
                call,
                compute_f0=True,
                replicate=index + 1,
            )
        )
    summary_design = _summarize(voicedesign_runs)
    first_ok = next((run for run in voicedesign_runs if "error" not in run), None)
    clone_runs: list[dict[str, Any]] = []
    sample_meta: dict[str, Any] = {}
    if first_ok is not None:
        sample_path = os.path.join(runner.samples_dir, first_ok["sample"])
        with open(sample_path, "rb") as handle:
            sample_raw = handle.read()
        sample_hash = hashlib.sha256(sample_raw).hexdigest()
        sample_meta = {
            "sample": first_ok["sample"],
            "sha256": sample_hash,
            "bytes": len(sample_raw),
            "mime": "audio/wav",
            "base64_bytes": len(audio_data_uri(sample_raw, "audio/wav")),
        }
        uri = audio_data_uri(sample_raw, "audio/wav")
        role_clone = _role_clone(sample_hash)
        for index in range(5):
            call = build_call(role_clone, params, P1_TEXT, audio_voice=uri)
            clone_runs.append(
                runner.run(
                    "P1",
                    f"p1_voiceclone_r{index + 1}",
                    call,
                    compute_f0=True,
                    replicate=index + 1,
                )
            )
    return {
        "description": description,
        "text": P1_TEXT,
        "voicedesign": summary_design,
        "voiceclone_sample": sample_meta,
        "voiceclone": _summarize(clone_runs),
        "listening": "待用户听测：同描述 5 次是否同一人、voiceclone 5 次是否同一人（1–5 分）",
    }


def run_p2(runner: PocRunner) -> dict[str, Any]:
    params_cache: dict[str, StudioLineParams] = {}
    emotions: dict[str, Any] = {}
    for emotion in P2_EMOTIONS:
        params = make_params(tags=[emotion])
        params_cache[emotion] = params
        runs: list[dict[str, Any]] = []
        for index in range(3):
            call = build_call(ROLE_PRESET, params, P2_TEXT)
            runs.append(
                runner.run("P2", f"p2_{emotion}_r{index + 1}", call, replicate=index + 1)
            )
        emotions[emotion] = _summarize(runs)
    return {
        "text": P2_TEXT,
        "voice": ROLE_PRESET["voice_id"],
        "emotions": emotions,
        "listening": "待用户听测：5 类情绪是否可区分（≥4/5）、同情绪 3 次是否稳定、音色是否明显漂移",
    }


def run_p3(runner: PocRunner) -> dict[str, Any]:
    baseline_call = build_call(ROLE_PRESET, make_params(), P3_TEXT)
    baseline = runner.run("P3", "p3_baseline", baseline_call)
    baseline_duration = baseline.get("duration_ms") or 0
    tags: dict[str, Any] = {}
    for raw_tag in P3_TAGS:
        safe = raw_tag.strip("（）")
        params = make_params(inline=[{"at": 0, "tag": raw_tag}])
        runs: list[dict[str, Any]] = []
        for index in range(3):
            call = build_call(ROLE_PRESET, params, P3_TEXT)
            runs.append(
                runner.run("P3", f"p3_{safe}_r{index + 1}", call, replicate=index + 1)
            )
        summary = _summarize(runs)
        durations = summary["duration_ms"]
        if durations and baseline_duration:
            summary["duration_ratio_vs_baseline"] = [
                round(duration / baseline_duration, 3) for duration in durations
            ]
        tags[raw_tag] = summary
    return {
        "text": P3_TEXT,
        "voice": ROLE_PRESET["voice_id"],
        "baseline": baseline,
        "tags": tags,
        "listening": "待用户听测：5 种标签是否可感、标签文字是否被念出（听 3 次逐条记录）",
    }


def _run_ffmpeg(ffmpeg: str, args: list[str]) -> None:
    result = subprocess.run([ffmpeg, "-hide_banner", "-y", *args], capture_output=True, timeout=180)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")[-600:]
        raise RuntimeError(f"ffmpeg failed ({result.returncode}): {stderr}")


def _p4_instruction(rate: float) -> str:
    """P0 实验用的「旧版指令语速」原文（产品代码已改为本地 atempo，此处固定保留以复现实验）。"""
    if rate == 1.0:
        return ""
    percent = int(round(abs(rate - 1.0) * 100))
    direction = "快" if rate > 1.0 else "慢"
    return f"用自然的语气说话，语速比平时{direction}{percent}%。"


def run_p4(runner: PocRunner) -> dict[str, Any]:
    instruction: dict[str, Any] = {}
    for rate in P4_RATES:
        runs: list[dict[str, Any]] = []
        for replicate in range(1, 4):
            call = {
                "model": MIMO_MODEL_PRESET,
                "user_content": _p4_instruction(rate),
                "assistant_content": P4_TEXT,
                "audio_voice": ROLE_PRESET["voice_id"],
            }
            name = f"p4_instr_{str(rate).replace('.', '_')}_r{replicate}"
            res = runner.run("P4", name, call, replicate=replicate)
            res["rate"] = rate
            res["target_duration_ratio"] = round(1.0 / rate, 4)
            runs.append(res)
        summary = _summarize(runs)
        summary["rate"] = rate
        summary["target_duration_ratio"] = round(1.0 / rate, 4)
        instruction[str(rate)] = summary
    base_duration = 0
    base_file = ""
    base_entry = instruction.get("1.0", {}).get("runs") or []
    first_base = next((run for run in base_entry if "error" not in run), None)
    if first_base is not None:
        base_duration = int(first_base["duration_ms"])
        base_file = os.path.join(runner.samples_dir, first_base["sample"])
    if base_duration:
        for entry in instruction.values():
            for run in entry.get("runs") or []:
                if "error" not in run:
                    run["duration_ratio_vs_base"] = round(
                        run["duration_ms"] / base_duration, 4
                    )
            ratios = [
                run["duration_ratio_vs_base"]
                for run in entry.get("runs") or []
                if run.get("duration_ratio_vs_base") is not None
            ]
            if ratios:
                entry["duration_ratio_range"] = [min(ratios), max(ratios)]
                entry["duration_ratio_mean"] = round(sum(ratios) / len(ratios), 4)
    for rate in (0.8, 1.25):
        if not base_file or not base_duration:
            continue
        out_name = f"p4_atempo_{str(rate).replace('.', '_')}.wav"
        out_path = os.path.join(runner.samples_dir, out_name)
        _run_ffmpeg(
            "ffmpeg",
            [
                "-i", base_file,
                "-filter:a", f"atempo={rate}",
                "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", out_path,
            ],
        )
        stats = wav_stats(out_path)
        instruction[str(rate)]["atempo"] = {
            "sample": out_name,
            "rate": rate,
            "duration_ms": stats["duration_ms"],
            "duration_ratio_vs_base": round(stats["duration_ms"] / base_duration, 4),
            "target_duration_ratio": round(1.0 / rate, 4),
        }
    return {
        "text": P4_TEXT,
        "voice": ROLE_PRESET["voice_id"],
        "base_duration_ms": base_duration,
        "rates": instruction,
        "listening": "待用户听测：指令变速与 atempo 的自然度（1–5 分）",
    }


def run_p5(runner: PocRunner) -> dict[str, Any]:
    call = build_call(ROLE_PRESET, make_params(), P5_TEXT)
    base = runner.run("P5", "p5_base", call, compute_f0=True)
    base_file = os.path.join(runner.samples_dir, base["sample"]) if "error" not in base else ""
    base_duration = int(base.get("duration_ms") or 0)
    variants: list[dict[str, Any]] = []
    if base_file:
        base_series = f0_series(base_file)
        for step in P5_STEPS:
            ratio = pitch_ratio(step)
            for formant in P5_FORMANTS:
                label = f"{'m' if step < 0 else 'p'}{abs(step):g}"
                out_name = f"p5_pitch_{label}_{formant}.wav"
                out_path = os.path.join(runner.samples_dir, out_name)
                _run_ffmpeg(
                    "ffmpeg",
                    [
                        "-i", base_file,
                        "-af",
                        f"rubberband=pitch={ratio:.8f}:tempo=1:formant={formant}:pitchq=quality",
                        "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", out_path,
                    ],
                )
                stats = wav_stats(out_path)
                f0 = estimate_f0_median(out_path)
                paired_ratio, pairs = paired_f0_ratio(base_series, f0_series(out_path))
                f0_error = (
                    round(abs(paired_ratio - ratio) / ratio, 4)
                    if paired_ratio is not None
                    else None
                )
                variants.append(
                    {
                        "sample": out_name,
                        "pitch_st": step,
                        "formant": formant,
                        "expected_pitch_ratio": round(ratio, 6),
                        "duration_ms": stats["duration_ms"],
                        "duration_delta_ms": stats["duration_ms"] - base_duration,
                        "f0_median_hz": f0,
                        "f0_ratio": paired_ratio,
                        "f0_pairs": pairs,
                        "f0_ratio_relative_error": f0_error,
                    }
                )
    return {
        "text": P5_TEXT,
        "voice": ROLE_PRESET["voice_id"],
        "base": base,
        "variants": variants,
        "listening": "待用户听测：±2/±4 半音 preserved vs shifted 自然度（1–5 分）",
    }


def run_p6(runner: PocRunner) -> dict[str, Any]:
    sentences = _p6_sentences()
    runs: list[dict[str, Any]] = []
    for index, sentence in enumerate(sentences, start=1):
        call = build_call(ROLE_PRESET, make_params(), sentence)
        res = runner.run("P6", f"p6_s{index:02d}", call)
        res["text_length"] = len(sentence)
        runs.append(res)
    ok = [run for run in runs if "error" not in run]
    failures = [run for run in runs if "error" in run]
    elapsed = [float(run["elapsed_sec"]) for run in ok if run.get("elapsed_sec") is not None]
    durations = [float(run["duration_ms"]) for run in ok]
    rates = sorted({run["sample_rate"] for run in ok})
    channel_sets = sorted({run["channels"] for run in ok})
    widths = sorted({run["sampwidth"] for run in ok})
    ratios = [
        round(run["duration_ms"] / max(1, run["text_length"]), 2) for run in ok
    ]
    return {
        "count": len(sentences),
        "ok": len(ok),
        "failed": len(failures),
        "failures": failures,
        "elapsed_sec": {
            "p50": _percentile(elapsed, 50),
            "p95": _percentile(elapsed, 95),
            "min": round(min(elapsed), 3) if elapsed else None,
            "max": round(max(elapsed), 3) if elapsed else None,
        },
        "duration_ms": {
            "p50": _percentile(durations, 50),
            "p95": _percentile(durations, 95),
        },
        "sample_rate_set": rates,
        "channels_set": channel_sets,
        "sampwidth_set": widths,
        "ms_per_char": {
            "p50": _percentile(ratios, 50),
            "p95": _percentile(ratios, 95),
        },
        "runs": runs,
    }


EXPERIMENTS = {
    "P1": run_p1,
    "P2": run_p2,
    "P3": run_p3,
    "P4": run_p4,
    "P5": run_p5,
    "P6": run_p6,
}


def _read_mimo_key() -> str:
    try:
        from secret_store import get_secret

        return (get_secret("mimo_api_key", "") or "").strip()
    except Exception:  # noqa: BLE001 - 凭据探测失败按未配置处理
        return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="MiMo TTS 真实链路 PoC（P0 批次 B）")
    parser.add_argument("--out", default=DEFAULT_JSON, help="结果 JSON 路径")
    parser.add_argument("--samples-dir", default=DEFAULT_SAMPLES, help="听测样本目录")
    parser.add_argument("--cache-dir", default=DEFAULT_CACHE, help="请求缓存目录")
    parser.add_argument("--only", default="", help="只跑指定实验，如 P1,P5")
    parser.add_argument("--no-cache", action="store_true", help="忽略缓存重新调用")
    parser.add_argument("--delay", type=float, default=0.25, help="每次真实调用后的等待秒数")
    args = parser.parse_args()

    api_key = _read_mimo_key()
    if not api_key:
        print("未找到 mimo_api_key（设置中未配置），无法运行真实链路 PoC。", file=sys.stderr)
        return 2
    selected = [
        name.strip().upper()
        for name in args.only.split(",")
        if name.strip()
    ] or list(EXPERIMENTS)
    unknown = [name for name in selected if name not in EXPERIMENTS]
    if unknown:
        print(f"未知实验：{unknown}（可选 {list(EXPERIMENTS)}）", file=sys.stderr)
        return 2

    client = MiMoStudioClient(lambda: api_key)
    runner = PocRunner(
        client,
        args.samples_dir,
        args.cache_dir,
        use_cache=not args.no_cache,
        delay_sec=args.delay,
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "ffmpeg": _ffmpeg_version(),
        },
        "models": {
            "preset": MIMO_MODEL_PRESET,
            "voicedesign": MIMO_MODEL_VOICEDESIGN,
            "voiceclone": MIMO_MODEL_VOICECLONE,
        },
        "samples_dir": os.path.relpath(args.samples_dir, _REPO_ROOT).replace("\\", "/"),
        "cache_dir": os.path.relpath(args.cache_dir, _REPO_ROOT).replace("\\", "/"),
        "selected": selected,
    }
    started = time.perf_counter()
    for name in selected:
        print(f"== {name} ==", flush=True)
        try:
            report[name.lower()] = EXPERIMENTS[name](runner)
        except Exception as exc:  # noqa: BLE001 - 单个实验失败不阻断其余实验
            report[name.lower()] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[FAIL] {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
    report["api_calls_last_run"] = {
        "real": runner.real_calls,
        "cached": runner.cached_calls,
        "failed": runner.failures,
        "note": "仅统计本次脚本进程；各实验 runs 保存完整样本数据与每次样本首次真实调用的耗时/缓存标记",
    }
    report["wall_sec"] = round(time.perf_counter() - started, 1)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(
        f"完成：real={runner.real_calls} cached={runner.cached_calls} "
        f"failed={runner.failures} wall={report['wall_sec']}s -> {args.out}"
    )
    return 0


def _ffmpeg_version() -> str:
    try:
        result = subprocess.run(["ffmpeg", "-version"], capture_output=True, timeout=15)
        first = result.stdout.decode("utf-8", errors="replace").splitlines()[0]
        return first[:120]
    except Exception:  # noqa: BLE001
        return "unavailable"


if __name__ == "__main__":
    sys.exit(main())
