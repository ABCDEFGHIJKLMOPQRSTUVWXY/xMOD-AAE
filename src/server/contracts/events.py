# -*- coding: utf-8 -*-
"""SSE 事件注册表（P3-01）。

单一事实来源：`SseEventPayloads` 的字段即事件名，字段类型即事件 data 的
契约；`EVENT_MODELS` 从这里派生，前端 `EventPayloadMap` 也从同一份 schema
生成。新增事件必须先进这里，否则 `tests/test_contracts.py` 的
「发射点 ⊆ 注册表」检查会失败。

无 data 的事件（pause / resume / stop / playback_finished / chapter_finished /
settings_changed）
在 schema 里是 `null`，生成到 TS 就是字面量 null。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from .models_analysis import (
    AnalysisDoneEvent,
    AnalysisProgressEvent,
    AnalysisStatusEvent,
)
from .models_playback import (
    PlaybackChunkChangedEvent,
    PlaybackErrorEvent,
    PlaybackIndexEvent,
    PlaybackPlanInvalidatedEvent,
    PlaybackPlayEvent,
    PlaybackProgressEvent,
    PlaybackStateEvent,
)


class BookScopedEvent(BaseModel):
    """只带书 ID 的刷新事件（characters_updated）。"""

    model_config = ConfigDict(title="BookScopedEvent")

    bookId: str


class ChaptersChangedEvent(BaseModel):
    """章节结构或当前章变化。

    续章时带目标章 chapterIndex（前端据此跟随）；分析/人工归属引起的整书
    刷新没有单一目标章，chapterIndex 省略。
    """

    model_config = ConfigDict(title="ChaptersChangedEvent")

    bookId: str
    chapterIndex: int | None = None


class SseEventPayloads(BaseModel):
    """fill_rate：`/api/events` 上所有事件的载荷契约（字段名 = event 名）。"""

    model_config = ConfigDict(title="SseEventPayloads")

    play: PlaybackPlayEvent
    buffering: PlaybackIndexEvent
    ready: PlaybackIndexEvent
    pause: None = None
    resume: None = None
    stop: None = None
    playback_finished: None = None
    chapter_finished: None = None
    chunk_changed: PlaybackChunkChangedEvent
    progress_updated: PlaybackProgressEvent
    state_changed: PlaybackStateEvent
    playback_error: PlaybackErrorEvent
    analysis_progress: AnalysisProgressEvent
    analysis_status: AnalysisStatusEvent
    analysis_done: AnalysisDoneEvent
    characters_updated: BookScopedEvent
    chapters_changed: ChaptersChangedEvent
    settings_changed: None = None
    playback_plan_invalidated: PlaybackPlanInvalidatedEvent


def _derive_event_models() -> dict[str, type[BaseModel] | None]:
    models: dict[str, type[BaseModel] | None] = {}
    for name, field in SseEventPayloads.model_fields.items():
        annotation = field.annotation
        models[name] = None if annotation is type(None) else annotation
    return models


EVENT_MODELS: dict[str, type[BaseModel] | None] = _derive_event_models()
EVENT_NAMES: tuple[str, ...] = tuple(EVENT_MODELS)


def validate_event_payload(event: str, data: Any) -> None:
    """按注册表校验一次事件载荷（测试与调试用；运行期不做额外校验开销）。"""
    if event not in EVENT_MODELS:
        raise KeyError(f"未注册的 SSE 事件：{event}")
    model = EVENT_MODELS[event]
    if model is None:
        if data is not None:
            raise ValueError(f"事件 {event} 不携带 data，收到 {data!r}")
        return
    model.model_validate(data)
