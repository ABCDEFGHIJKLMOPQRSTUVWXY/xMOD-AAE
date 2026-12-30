# -*- coding: utf-8 -*-
"""契约 DTO：Studio（语音合成编辑器，M1）。

字段名即线上字段名（camelCase）。句级参数模型直接复用 ``studio.params``
的 pydantic 模型（同一事实来源，避免两套定义漂移）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from studio.params import StudioEmotion, StudioInlineTag, StudioLineParams

VoiceMode = Literal["preset", "voicedesign", "voiceclone"]
LineKind = Literal["narration", "dialogue"]
LineStatus = Literal["pending", "ok", "stale", "failed"]
JobStatus = Literal["queued", "running", "done", "part", "failed"]


class StudioRole(BaseModel):
    model_config = ConfigDict(title="StudioRole")

    id: str
    projectId: str
    name: str
    alias: str
    color: str
    voiceMode: VoiceMode
    driverId: str
    voiceId: str
    voiceDescription: str
    locked: bool
    createdAt: str
    updatedAt: str


class StudioLine(BaseModel):
    model_config = ConfigDict(title="StudioLine")

    id: str
    projectId: str
    idx: int
    kind: LineKind
    text: str
    roleId: str | None
    params: StudioLineParams
    locked: bool
    status: LineStatus
    audioKey: str
    durationMs: int
    error: str
    updatedAt: str
    audioUrl: str | None = None


class StudioProjectSummary(BaseModel):
    model_config = ConfigDict(title="StudioProjectSummary")

    id: str
    title: str
    lineCount: int
    createdAt: str
    updatedAt: str


class StudioProjectList(BaseModel):
    model_config = ConfigDict(title="StudioProjectList")

    projects: list[StudioProjectSummary]


class StudioProjectDetail(BaseModel):
    model_config = ConfigDict(title="StudioProjectDetail")

    id: str
    title: str
    createdAt: str
    updatedAt: str
    narratorRoleId: str
    roles: list[StudioRole]
    lines: list[StudioLine]


class StudioProjectCreateBody(BaseModel):
    model_config = ConfigDict(title="StudioProjectCreateBody")

    title: str = ""
    text: str


class StudioProjectPatchBody(BaseModel):
    model_config = ConfigDict(title="StudioProjectPatchBody")

    title: str


class StudioSplitBody(BaseModel):
    model_config = ConfigDict(title="StudioSplitBody")

    text: str


class StudioRoleCreateBody(BaseModel):
    model_config = ConfigDict(title="StudioRoleCreateBody")

    name: str
    alias: str = ""
    color: str = ""
    voiceMode: Literal["preset", "voicedesign"] = "preset"
    voiceId: str = ""
    voiceDescription: str = ""


class StudioRolePatchBody(BaseModel):
    model_config = ConfigDict(title="StudioRolePatchBody")

    name: str | None = None
    alias: str | None = None
    color: str | None = None
    voiceMode: VoiceMode | None = None
    voiceId: str | None = None
    voiceDescription: str | None = None


class StudioLinePatchBody(BaseModel):
    model_config = ConfigDict(title="StudioLinePatchBody")

    text: str | None = None
    roleId: str | None = None
    params: StudioLineParams | None = None
    locked: bool | None = None


class StudioRenderBody(BaseModel):
    model_config = ConfigDict(title="StudioRenderBody")

    force: bool = False


class StudioTake(BaseModel):
    model_config = ConfigDict(title="StudioTake")

    id: str
    lineId: str
    cacheKey: str
    params: StudioLineParams
    selected: bool
    createdAt: str
    audioUrl: str


class StudioLineTakesResponse(BaseModel):
    model_config = ConfigDict(title="StudioLineTakesResponse")

    takes: list[StudioTake]


class StudioRenderProjectBody(BaseModel):
    model_config = ConfigDict(title="StudioRenderProjectBody")

    lineIds: list[str] | None = None
    staleOnly: bool = True
    force: bool = False


class StudioJobAccepted(BaseModel):
    model_config = ConfigDict(title="StudioJobAccepted")

    jobId: str
    total: int


class StudioJobError(BaseModel):
    model_config = ConfigDict(title="StudioJobError")

    lineId: str
    error: str


class StudioJob(BaseModel):
    model_config = ConfigDict(title="StudioJob")

    jobId: str
    projectId: str
    status: JobStatus
    total: int
    done: int
    failed: int
    currentLineId: str
    errors: list[StudioJobError]
    createdAt: str


class StudioExportBody(BaseModel):
    model_config = ConfigDict(title="StudioExportBody")

    format: Literal["mp3", "wav"] = "mp3"
    autoRender: bool = True


class StudioTimelineLine(BaseModel):
    model_config = ConfigDict(title="StudioTimelineLine")

    lineId: str
    idx: int
    roleId: str | None
    roleName: str
    kind: str
    text: str
    startMs: int
    endMs: int


class StudioTimeline(BaseModel):
    model_config = ConfigDict(title="StudioTimeline")

    projectId: str
    durationMs: int
    lines: list[StudioTimelineLine]


class StudioExport(BaseModel):
    model_config = ConfigDict(title="StudioExport")

    exportId: str
    projectId: str
    format: Literal["mp3", "wav"]
    fileName: str
    downloadUrl: str
    durationMs: int
    lineCount: int
    createdAt: str
    timeline: StudioTimeline


class StudioEmotionTagGroup(BaseModel):
    model_config = ConfigDict(title="StudioEmotionTagGroup")

    label: str
    tags: list[str]


class StudioEmotionTagsResponse(BaseModel):
    model_config = ConfigDict(title="StudioEmotionTagsResponse")

    groups: list[StudioEmotionTagGroup]


__all__ = [
    "LineKind",
    "LineStatus",
    "JobStatus",
    "StudioEmotion",
    "StudioEmotionTagGroup",
    "StudioEmotionTagsResponse",
    "StudioExport",
    "StudioExportBody",
    "StudioInlineTag",
    "StudioJob",
    "StudioJobAccepted",
    "StudioJobError",
    "StudioLine",
    "StudioLineParams",
    "StudioLinePatchBody",
    "StudioLineTakesResponse",
    "StudioProjectCreateBody",
    "StudioProjectDetail",
    "StudioProjectList",
    "StudioProjectPatchBody",
    "StudioProjectSummary",
    "StudioRenderBody",
    "StudioRenderProjectBody",
    "StudioRole",
    "StudioRoleCreateBody",
    "StudioRolePatchBody",
    "StudioSplitBody",
    "StudioTake",
    "StudioTimeline",
    "StudioTimelineLine",
    "VoiceMode",
]
