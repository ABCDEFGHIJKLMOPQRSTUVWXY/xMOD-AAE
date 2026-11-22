# -*- coding: utf-8 -*-
"""V1 LLM 调用层（M10 收尾后瘦身为纯调用层）。

V2 分析流水线经 analysis_pipeline.analyzer.make_llm_caller 组合复用：
JSON 模式 + 4xx 重试 + 解析失败自纠错；角色分析业务逻辑已下沉到
analysis_pipeline（analyzer / resolution / validator / state_manager）。

本模块仅保留：
- CharacterProfile（V1 画像 dataclass，voice_mapper/UI 适配仍使用）
- 底层调用：_call_llm（按 llm_mode 路由）/ _call_ollama / _call_cloud_api
- _parse_json_response（宽松 JSON 解析）
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field

import httpx


@dataclass
class CharacterProfile:
    name: str
    gender: str = "未知"
    age_group: str = "未知"
    personality: list[str] = field(default_factory=list)
    role_type: str = "未知"
    speaking_style: str = ""
    summary: str = ""
    voice_id: str = ""


_TEXT_TASK_EXCLUDED = ("vl", "vision", "clip", "llava", "minicpm-v")

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}", re.MULTILINE)
_JSON_ARRAY_RE = re.compile(r"\[[\s\S]*\]", re.MULTILINE)


class LLMAnalyzer:
    def __init__(self, settings: dict[str, str]):
        self.last_usage: dict | None = None
        self._settings = settings
        self._ollama_available: bool | None = None
        self._client: httpx.Client | None = None
        self._available_ollama_models: list[str] = []

    def probe_ollama(self) -> bool:
        if self._ollama_available is not None:
            return self._ollama_available
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0)) as client:
                resp = client.get("http://localhost:11434/api/tags")
                if resp.status_code == 200:
                    data = resp.json()
                    models = data.get("models", [])
                    self._available_ollama_models = [
                        m.get("name", m.get("model", ""))
                        for m in models
                    ]
                    self._ollama_available = True
                else:
                    self._ollama_available = False
        except Exception:
            self._ollama_available = False
        return self._ollama_available

    def _resolve_ollama_model(self) -> str:
        """Pick the best available Ollama model, preferring Chinese-capable text models."""
        configured = self._settings.get("llm_model", "")

        text_models = [
            m for m in self._available_ollama_models
            if not any(tok in m for tok in _TEXT_TASK_EXCLUDED)
        ]

        if configured and configured in self._available_ollama_models:
            if configured in text_models:
                return configured
        if configured:
            for m in text_models:
                if configured in m:
                    return m

        preferred = ["qwen2.5:7b", "qwen2.5:3b", "qwen2:7b", "qwen2:3b",
                     "qwen:7b", "qwen:4b", "qwen:3b", "llama3-chinese",
                     "yi:6b", "yi:9b", "llama3.1:8b", "llama3:8b",
                     "gemma2:9b", "mistral:7b"]
        for p in preferred:
            for m in text_models:
                if m == p or m.startswith(p):
                    return m

        if text_models:
            return text_models[0]
        if self._available_ollama_models:
            print(
                "[LLMAnalyzer] 本地仅有视觉模型，文本角色分析效果可能很差",
                file=sys.stderr,
            )
            return self._available_ollama_models[0]
        return "qwen2.5:7b"

    @staticmethod
    def _dict_to_profile(data: dict) -> CharacterProfile:
        return CharacterProfile(
            name=data.get("name", "未知"),
            gender=data.get("gender", "未知"),
            age_group=data.get("age_group", "未知"),
            personality=data.get("personality", []) or [],
            role_type=data.get("role_type", "未知"),
            speaking_style=data.get("speaking_style", "") or "",
            summary=data.get("summary", "") or "",
        )

    def _call_llm(self, messages: list[dict], system_prompt: str = "", timeout_sec: float = 60.0) -> dict | list | None:
        if system_prompt:
            messages = [{"role": "system", "content": system_prompt}] + messages

        mode = self._settings.get("llm_mode", "ollama")
        if mode == "cloud":
            return self._call_cloud_api(messages, timeout_sec=timeout_sec)

        if not self.probe_ollama():
            raise RuntimeError(
                "Ollama 不可用：请先启动 Ollama，或在设置中切换到云端 API"
            )
        return self._call_ollama(messages, timeout_sec=timeout_sec)

    def _call_ollama(self, messages: list[dict], timeout_sec: float = 60.0) -> dict | list | None:
        model = self._resolve_ollama_model()
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "format": "json",  # require strict JSON output (Ollama >= 0.3.4)
        }
        try:
            resp = httpx.post(
                "http://localhost:11434/api/chat",
                json=payload,
                timeout=httpx.Timeout(timeout_sec),
            )
            resp.raise_for_status()
            data = resp.json()
            self.last_usage = self._usage_from(data)
            content = data.get("message", {}).get("content", "")
            return self._parse_json_response(content)
        except Exception as exc:
            print(f"[LLMAnalyzer] Ollama call failed (model={model}): {exc}", file=sys.stderr)
            return None

    def _call_cloud_api(
        self, messages: list[dict], timeout_sec: float = 30.0
    ) -> dict | list | None:
        api_url = self._settings.get("llm_endpoint", "")
        api_key = self._settings.get("llm_api_key", "")
        model_name = self._settings.get("llm_model", "gpt-4o-mini")

        if not api_url or not api_key:
            raise RuntimeError(
                "云端 API 未配置：请在设置中填写 API 端点和密钥"
            )

        base_payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.3,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        def post(payload):
            resp = httpx.post(
                api_url,
                json=payload,
                headers=headers,
                timeout=httpx.Timeout(timeout_sec),
            )
            resp.raise_for_status()
            data = resp.json()
            self.last_usage = self._usage_from(data)
            content = ""
            if "choices" in data and len(data["choices"]) > 0:
                content = data["choices"][0].get("message", {}).get("content", "")
            elif "message" in data:
                content = data["message"].get("content", "")
            return content

        # 首选严格 JSON 模式；仅当端点返回 4xx（不支持 response_format）时，
        # 去掉该字段重试一次。超时等其他错误不重试，交由上游自纠错逻辑处理。
        try:
            content = post({**base_payload, "response_format": {"type": "json_object"}})
        except httpx.HTTPStatusError as exc:
            if 400 <= exc.response.status_code < 500:
                print(
                    f"[LLMAnalyzer] Cloud API (json mode) 4xx, retrying w/o response_format: "
                    f"{exc.response.status_code}",
                    file=sys.stderr,
                )
                try:
                    content = post(base_payload)
                except Exception as exc2:
                    print(f"[LLMAnalyzer] Cloud API call failed: {exc2}", file=sys.stderr)
                    return None
            else:
                print(
                    f"[LLMAnalyzer] Cloud API (json mode) failed: {exc.response.status_code}",
                    file=sys.stderr,
                )
                return None
        except Exception as exc:
            print(f"[LLMAnalyzer] Cloud API (json mode) failed: {exc}", file=sys.stderr)
            return None
        return self._parse_json_response(content)

    @staticmethod
    def _usage_from(data: dict) -> dict | None:
        """把云端 usage / Ollama eval_count 归一到同一组名字；没有则 None。"""
        if not isinstance(data, dict):
            return None
        usage = data.get("usage") or {}
        if usage:
            return {
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
            }
        prompt = data.get("prompt_eval_count")
        completion = data.get("eval_count")
        if prompt is None and completion is None:
            return None
        return {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": (prompt or 0) + (completion or 0),
        }

    def _parse_json_response(self, text: str) -> dict | list | None:
        if not text:
            return None
        cleaned = text.strip()

        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
            cleaned = cleaned.strip()

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            print(
                f"[LLMAnalyzer][dbg] whole-text json.loads failed: {exc.msg} @col {exc.pos}",
                file=sys.stderr,
            )

        array_match = _JSON_ARRAY_RE.search(cleaned)
        if array_match:
            try:
                return json.loads(array_match.group())
            except json.JSONDecodeError as exc:
                print(
                    f"[LLMAnalyzer][dbg] array regex matched but loads failed: "
                    f"{exc.msg} @col {exc.pos}; span=len{len(array_match.group())}",
                    file=sys.stderr,
                )
        else:
            print("[LLMAnalyzer][dbg] no '[' found in whole response", file=sys.stderr)

        object_match = _JSON_BLOCK_RE.search(cleaned)
        if object_match:
            try:
                return json.loads(object_match.group())
            except json.JSONDecodeError as exc:
                print(
                    f"[LLMAnalyzer][dbg] object regex matched but loads failed: "
                    f"{exc.msg} @col {exc.pos}; span=len{len(object_match.group())}",
                    file=sys.stderr,
                )
        else:
            print("[LLMAnalyzer][dbg] no '{' found in whole response", file=sys.stderr)

        print(
            f"[LLMAnalyzer] Failed to parse JSON response (full {len(text)} chars). "
            f"Tails-300: {text[-300:]}",
            file=sys.stderr,
        )
        return None
