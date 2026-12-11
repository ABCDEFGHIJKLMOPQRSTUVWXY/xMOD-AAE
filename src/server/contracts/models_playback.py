# -*- coding: utf-8 -*-
"""契约 DTO：播放组（快照、控制请求、ack、SSE 载荷）。

四标识（sessionId/generation/playRequestId/audioChunkId）属 P3-06 的实现；
本文件冻结的是 **当前 v1 线上形状**，草案 fixture 仍是 P3-06 的目标样例。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PlaybackSnapshot(BaseModel):
    """GET /api/playback/state 与控制端点的统一返回（单会话状态机快照）。"""

    model_config = ConfigDict(title="PlaybackSnapshot")

    loaded: bool
    sessionId: str
    generation: int
    version: int
    activeClientId: str
    pendingPlayRequestId: str | None
    bookId: str | None
    chapterIndex: int
    chapterTitle: str
    chunkIndex: int
    totalChunks: int
    playing: bool
    paused: bool
    waiting: int | None
    speed: float
    volume: float
    error: str | None


class AudioPreviewBody(BaseModel):
    """音色试听请求：只给文本/音色/驱动，不进入正文队列。"""

    model_config = ConfigDict(title="AudioPreviewBody")

    text: str = Field(min_length=1)
    voiceId: str = Field(min_length=1)
    driver: str = "edge-tts"
    voiceParams: dict[str, Any] | None = None


class AudioPreviewResult(BaseModel):
    """试听结果：缓存键即 download URL 的一部分。"""

    model_config = ConfigDict(title="AudioPreviewResult")

    chunkId: str
    url: str
    format: str
    durationMs: float
    cached: bool


class TakeoverBody(BaseModel):
    """显式接管播放控制权（多标签页里只有活动客户端能推进正文）。"""

    model_config = ConfigDict(title="TakeoverBody")

    clientId: str


class PlaybackLoadBody(BaseModel):
    model_config = ConfigDict(title="PlaybackLoadBody")

    bookId: str
    chapterIndex: int = Field(ge=0)


class PlaybackPlayBody(BaseModel):
    model_config = ConfigDict(title="PlaybackPlayBody")

    bookId: str | None = None
    chapterIndex: int | None = Field(default=None, ge=0)


class PlaybackSeekBody(BaseModel):
    model_config = ConfigDict(title="PlaybackSeekBody")

    index: int = Field(ge=0)


class PlaybackSpeedBody(BaseModel):
    model_config = ConfigDict(title="PlaybackSpeedBody")

    speed: float = Field(ge=0.25, le=3.0)


class PlaybackVolumeBody(BaseModel):
    model_config = ConfigDict(title="PlaybackVolumeBody")

    volume: float = Field(ge=0.0, le=1.0)


class PlaybackAckBody(BaseModel):
    """客户端 ACK。票据四标识齐全时严格匹配；缺省 = 过渡期旧客户端。

    ``generation`` 是播放代次（不是页面版本），与 play 指令里的值一致才生效。
    """

    model_config = ConfigDict(title="PlaybackAckBody")

    index: int = Field(ge=0)
    message: str = ""
    sessionId: str | None = None
    generation: int | None = None
    playRequestId: str | None = None
    audioChunkId: str | None = None


class AckResult(BaseModel):
    """ACK 处理结果：``applied=false`` 表示这条 ACK 被丢弃（没有推进正文）。"""

    model_config = ConfigDict(title="AckResult")

    ok: bool
    applied: bool
    reason: str
    version: int


class PlaybackEventEnvelope(BaseModel):
    """播放事件公共信封：会话 + 代次 + 单调版本（P3-06）。"""

    model_config = ConfigDict(title="PlaybackEventEnvelope")

    sessionId: str
    generation: int
    version: int


class PlaybackPlayEvent(PlaybackEventEnvelope):
    model_config = ConfigDict(title="PlaybackPlayEvent")

    index: int
    url: str
    rate: float
    playRequestId: str
    audioChunkId: str


class PlaybackIndexEvent(PlaybackEventEnvelope):
    model_config = ConfigDict(title="PlaybackIndexEvent")

    index: int


class PlaybackChunkChangedEvent(PlaybackEventEnvelope):
    model_config = ConfigDict(title="PlaybackChunkChangedEvent")

    index: int
    paraIndex: int
    start: int
    end: int


class PlaybackProgressEvent(PlaybackEventEnvelope):
    model_config = ConfigDict(title="PlaybackProgressEvent")

    index: int
    total: int


class PlaybackStateEvent(PlaybackEventEnvelope):
    """播放状态、当前章节和活动客户端。"""

    model_config = ConfigDict(title="PlaybackStateEvent")

    playing: bool
    paused: bool
    activeClientId: str | None = None
    bookId: str | None = None
    chapterIndex: int | None = None
    chapterTitle: str | None = None
    chunkIndex: int | None = None
    totalChunks: int | None = None


class PlaybackErrorEvent(PlaybackEventEnvelope):
    model_config = ConfigDict(title="PlaybackErrorEvent")

    message: str


class PlaybackPlanInvalidatedEvent(BaseModel):
    """播放计划失效意图（声音/驱动变化后由 P3-08 消费重建计划）。"""

    model_config = ConfigDict(title="PlaybackPlanInvalidatedEvent")

    reason: str
    keys: list[str]


class AudioPendingResponse(BaseModel):
    """音频未就绪（HTTP 404 + {pending:true}，客户端据此进入等待态）。"""

    model_config = ConfigDict(title="AudioPendingResponse")

    pending: Literal[True]
