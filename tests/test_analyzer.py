# -*- coding: utf-8 -*-
"""M4 验收（analyzer 层）：提示词组装、segment_id 注入、自纠错、4xx 重试。"""
import json

import httpx
import pytest

from analysis_pipeline.analyzer import Analyzer, make_llm_caller
from analysis_pipeline.context_builder import ContextBuilder
from analysis_pipeline.models import AnalysisChunk

_OLLAMA_SETTINGS = {"llm_mode": "ollama", "llm_model": "qwen2.5:7b"}
_CLOUD_SETTINGS = {
    "llm_mode": "cloud",
    "llm_endpoint": "https://example.com/v1/chat/completions",
    "llm_api_key": "test-key",
    "llm_model": "deepseek-chat",
}

_VALID_RESPONSE = {
    "block_summary": "归乡",
    "scenes": [{"summary": "村口重逢", "location": "村口", "time_context": "傍晚"}],
    "dialogues": [
        {
            "segment_id": "ch0:p9:s0",
            "speaker_id": "char_003",
            "speaker_name": "张三",
            "confidence": 0.95,
            "tone": "激动",
        },
        {
            "segment_id": "seg_invented",
            "speaker_id": "char_999",
            "speaker_name": "李四",
            "confidence": 0.8,
        },
    ],
    "new_characters": [],
    "character_updates": [],
    "relationship_updates": [],
    "events": ["李耀归来"],
    "facts": [],
}


def _stub_ollama_post(monkeypatch, queue):
    """queue: [str 内容 或 Exception]；记录每次请求。"""
    calls: list[dict] = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers})
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        data = {"message": {"content": item}}

        class Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return data

        return Resp()

    monkeypatch.setattr("character_engine.llm_analyzer.httpx.post", fake_post)
    monkeypatch.setattr(
        "character_engine.llm_analyzer.LLMAnalyzer.probe_ollama",
        lambda self: True,
    )
    return calls


def _context(text: str = "正文内容。"):
    builder = ContextBuilder(budget_tokens=2000, overlap_size=500)
    chunk = AnalysisChunk(
        chunk_id="b:c0",
        book_id="b",
        chapter_id=1,
        chapter_index=1,
        sequence=0,
        text=text,
        global_start=0,
        global_end=len(text),
    )
    return builder.build([chunk], 0)


def _marked_and_segments():
    marked = "张三迎上去，拱手道：【对话1】李师兄，师父等你多时了。【/对话】"
    segment_list = [
        {"segment_id": "ch0:p9:s0", "text": "李师兄，师父等你多时了。"}
    ]
    return marked, segment_list


def test_analyze_chunk_normalizes_result(monkeypatch):
    calls = _stub_ollama_post(monkeypatch, [json.dumps(_VALID_RESPONSE, ensure_ascii=False)])
    analyzer = Analyzer(make_llm_caller(_OLLAMA_SETTINGS))
    marked, segment_list = _marked_and_segments()

    result = analyzer.analyze_chunk(_context(), marked, segment_list)
    assert result is not None
    assert result["block_summary"] == "归乡"
    assert result["scenes"][0]["location"] == "村口"
    # 伪造 segment_id 保留并标记 invented，交给 validator 判硬失败（P1-03）
    assert len(result["dialogues"]) == 2
    assert result["dialogues"][0]["speaker_name"] == "张三"
    assert result["dialogues"][0]["confidence"] == 0.95
    assert result["dialogues"][0]["invented"] is False
    assert result["dialogues"][1]["segment_id"] == "seg_invented"
    assert result["dialogues"][1]["invented"] is True
    assert result["events"] == ["李耀归来"]
    assert calls[0]["url"] == "http://localhost:11434/api/chat"


def test_prompt_contains_markers_and_segment_ids(monkeypatch):
    calls = _stub_ollama_post(monkeypatch, [json.dumps(_VALID_RESPONSE, ensure_ascii=False)])
    analyzer = Analyzer(make_llm_caller(_OLLAMA_SETTINGS))
    marked, segment_list = _marked_and_segments()

    analyzer.analyze_chunk(_context(), marked, segment_list)
    user_content = next(
        m["content"]
        for m in calls[0]["json"]["messages"]
        if m["role"] == "user" and "【当前分析块】" in m["content"]
    )
    assert "【对话1】李师兄，师父等你多时了。【/对话】" in user_content
    assert "ch0:p9:s0" in user_content
    assert "【对白清单】" in user_content


def test_self_correction_retry(monkeypatch):
    calls = _stub_ollama_post(
        monkeypatch,
        ["这不是 JSON {{{", json.dumps(_VALID_RESPONSE, ensure_ascii=False)],
    )
    analyzer = Analyzer(make_llm_caller(_OLLAMA_SETTINGS))
    marked, segment_list = _marked_and_segments()

    result = analyzer.analyze_chunk(_context(), marked, segment_list)
    assert result is not None
    assert len(calls) == 2
    # 第二次请求带自纠错消息（3 条 user/assistant 消息）
    assert len(calls[1]["json"]["messages"]) == 4  # system + 3


def test_retry_fails_both_returns_none(monkeypatch):
    calls = _stub_ollama_post(monkeypatch, ["垃圾输出", "还是垃圾"])
    analyzer = Analyzer(make_llm_caller(_OLLAMA_SETTINGS))
    marked, segment_list = _marked_and_segments()

    assert analyzer.analyze_chunk(_context(), marked, segment_list) is None
    assert len(calls) == 2


def test_cloud_4xx_retries_without_response_format(monkeypatch):
    req = httpx.Request("POST", _CLOUD_SETTINGS["llm_endpoint"])
    err = httpx.HTTPStatusError("400 Bad Request", request=req, response=httpx.Response(400, request=req))
    calls = _stub_ollama_post(
        monkeypatch, [err, json.dumps(_VALID_RESPONSE, ensure_ascii=False)]
    )
    analyzer = Analyzer(make_llm_caller(_CLOUD_SETTINGS))
    marked, segment_list = _marked_and_segments()

    result = analyzer.analyze_chunk(_context(), marked, segment_list)
    assert result is not None
    assert len(calls) == 2
    assert "response_format" in calls[0]["json"]
    assert "response_format" not in calls[1]["json"]
    assert calls[0]["json"]["model"] == "deepseek-chat"


def test_cloud_5xx_no_retry(monkeypatch):
    """5xx 不重试，直接交上游自纠错（第二次请求为自纠错消息）。"""
    req = httpx.Request("POST", _CLOUD_SETTINGS["llm_endpoint"])
    err = httpx.HTTPStatusError("500 Server Error", request=req, response=httpx.Response(500, request=req))
    calls = _stub_ollama_post(
        monkeypatch, [err, json.dumps(_VALID_RESPONSE, ensure_ascii=False)]
    )
    analyzer = Analyzer(make_llm_caller(_CLOUD_SETTINGS))
    marked, segment_list = _marked_and_segments()

    result = analyzer.analyze_chunk(_context(), marked, segment_list)
    assert result is not None
    assert len(calls) == 2  # 第二次是自纠错重试（非 4xx 重试）
    assert len(calls[1]["json"]["messages"]) == 4


def test_cloud_unconfigured_raises(monkeypatch):
    settings = {"llm_mode": "cloud", "llm_endpoint": "", "llm_api_key": ""}
    analyzer = Analyzer(make_llm_caller(settings))
    marked, segment_list = _marked_and_segments()
    with pytest.raises(RuntimeError, match="云端 API 未配置"):
        analyzer.analyze_chunk(_context(), marked, segment_list)


def test_confidence_clamped():
    analyzer = Analyzer(make_llm_caller(_OLLAMA_SETTINGS))
    raw = {
        "block_summary": "",
        "scenes": [],
        "dialogues": [
            {
                "segment_id": "ch0:p9:s0",
                "speaker_name": "张三",
                "confidence": 1.7,
            },
            {
                "segment_id": "ch0:p9:s0",
                "speaker_name": "李四",
                "confidence": "abc",
            },
        ],
        "new_characters": [],
        "character_updates": [],
        "relationship_updates": [],
        "events": [],
        "facts": [],
    }
    result = analyzer._normalize(raw, {"ch0:p9:s0"})
    confidences = [d["confidence"] for d in result["dialogues"]]
    assert confidences == [1.0, 0.0]
