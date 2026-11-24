# -*- coding: utf-8 -*-
"""契约 DTO：任务组（analysis start/reanalyze/cancel/status + 事件载荷）。

状态双层：`state` 是旧 5 态（done 覆盖 completed/partial），`phase` 是完整
生命周期（契约 §5）。P3-01 冻结两者共存，P4 页面按 phase 展示。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

AnalysisPhase = Literal[
    "queued",
    "running",
    "cancelling",
    "completed",
    "partial",
    "failed",
    "cancelled",
    "interrupted",
]

LegacyState = Literal["idle", "running", "done", "failed", "cancelled", "interrupted"]

JobKind = Literal["full", "reanalyze"]


class AnalysisStatus(BaseModel):
    """GET /api/analysis/status 与 cancel 的返回（fixture: analysis_job.v1.json）。"""

    model_config = ConfigDict(title="AnalysisStatus")

    state: LegacyState
    phase: AnalysisPhase | None = None
    jobId: str | None = None
    kind: JobKind | None = None
    bookId: str | None = None
    segmentIds: list[str] | None = None
    current: int | None = None
    total: int | None = None
    message: str | None = None
    error: str | None = None
    resultCount: int | None = None
    cancelSeq: int | None = None
    cancelling: bool | None = None
    interrupted: bool | None = None


class AnalysisStartResponse(BaseModel):
    """POST /api/analysis/start|reanalyze 的返回（reanalyze 额外带 segmentIds）。"""

    model_config = ConfigDict(title="AnalysisStartResponse")

    state: LegacyState
    phase: AnalysisPhase
    jobId: str
    kind: JobKind
    bookId: str
    segmentIds: list[str] | None = None


class StartAnalysisBody(BaseModel):
    model_config = ConfigDict(title="StartAnalysisBody")

    bookId: str


class ReanalyzeBody(BaseModel):
    model_config = ConfigDict(title="ReanalyzeBody")

    bookId: str
    segmentIds: list[str] = []


class AnalysisProgressEvent(BaseModel):
    model_config = ConfigDict(title="AnalysisProgressEvent")

    jobId: str
    bookId: str
    current: int
    total: int
    message: str


class AnalysisStatusEvent(BaseModel):
    """SSE analysis_status 载荷。

    比 AnalysisStatus 少：status 快照带 segmentIds/cancelSeq，事件不带；
    cancel 立即广播的事件也省略 current/total/message/error/resultCount。
    """

    model_config = ConfigDict(title="AnalysisStatusEvent")

    state: LegacyState
    phase: AnalysisPhase | None = None
    jobId: str | None = None
    kind: JobKind | None = None
    bookId: str | None = None
    current: int | None = None
    total: int | None = None
    message: str | None = None
    error: str | None = None
    resultCount: int | None = None
    cancelling: bool | None = None


class AnalysisDoneEvent(BaseModel):
    model_config = ConfigDict(title="AnalysisDoneEvent")

    jobId: str
    bookId: str
    kind: JobKind
    count: int
