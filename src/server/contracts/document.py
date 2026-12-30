# -*- coding: utf-8 -*-
"""契约根文档：把所有 DTO 聚成一份 JSON Schema（P3-01 的唯一事实来源）。

生成链路：

    src/server/contracts/*.py  (pydantic v2)
        → contract_schema()    （JSON Schema 2020-12，$defs 收全部模型）
        → scripts/gen_web_contract.py
        → docs/contracts/schema/contract.v1.json
        → web/src/api/contract.gen.ts

`schema_digest()` 是 `$defs` 的稳定哈希：`/api/contract` 回给客户端做自检，
生成的 TS 头部也带上它，任何一端手改都会对不上。
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, create_model

from .events import SseEventPayloads
from .models_analysis import (
    AnalysisDoneEvent,
    AnalysisProgressEvent,
    AnalysisStartResponse,
    AnalysisStatus,
    AnalysisStatusEvent,
    ReanalyzeBody,
    StartAnalysisBody,
)
from .models_catalog import (
    AssignedVoice,
    AssignSpeakerBody,
    AutoAssignResult,
    Book,
    ChapterListItem,
    ChapterListResponse,
    ChapterView,
    Character,
    MappingPendingItem,
    OkResponse,
    Paragraph,
    ParagraphSegment,
    PositionBody,
    RenameCharacterBody,
    ViewChunk,
    VoiceBody,
)
from .models_playback import (
    AckResult,
    AudioPendingResponse,
    AudioPreviewBody,
    AudioPreviewResult,
    PlaybackEventEnvelope,
    PlaybackPlanInvalidatedEvent,
    PlaybackAckBody,
    PlaybackChunkChangedEvent,
    PlaybackErrorEvent,
    PlaybackIndexEvent,
    PlaybackLoadBody,
    PlaybackPlayBody,
    PlaybackPlayEvent,
    PlaybackProgressEvent,
    PlaybackSeekBody,
    PlaybackSnapshot,
    PlaybackSpeedBody,
    PlaybackStateEvent,
    PlaybackVolumeBody,
    TakeoverBody,
)
from .models_settings import (
    CacheClearResponse,
    CacheInfo,
    ContractInfo,
    DriverSummary,
    DriverVoicesResponse,
    HealthResponse,
    LlmTestBody,
    LlmTestResponse,
    RejectedSetting,
    SettingsBody,
    SettingsPatchResult,
    SettingsView,
    VoiceDriversResponse,
    VoiceInfo,
)
from .models_studio import (
    StudioCacheClearResult,
    StudioDesignSamplesBody,
    StudioEmotion,
    StudioEmotionTagGroup,
    StudioEmotionTagsResponse,
    StudioExport,
    StudioExportBody,
    StudioInlineTag,
    StudioJob,
    StudioJobAccepted,
    StudioJobError,
    StudioLabelBody,
    StudioLabelFailure,
    StudioLabelResult,
    StudioLine,
    StudioLineParams,
    StudioLinePatchBody,
    StudioLineTakesResponse,
    StudioProjectCreateBody,
    StudioProjectDetail,
    StudioProjectList,
    StudioProjectPatchBody,
    StudioProjectSummary,
    StudioRenderBody,
    StudioRenderProjectBody,
    StudioRole,
    StudioRoleCreateBody,
    StudioRolePatchBody,
    StudioSample,
    StudioSamplesResponse,
    StudioSelectSampleBody,
    StudioSplitBody,
    StudioTake,
    StudioTimeline,
    StudioTimelineLine,
    StudioUploadSampleBody,
)

GROUP_MODELS: dict[str, tuple[tuple[str, Any], ...]] = {
    "catalog": (
        ("Book", Book),
        ("ChapterListItem", ChapterListItem),
        ("ChapterListResponse", ChapterListResponse),
        ("ParagraphSegment", ParagraphSegment),
        ("Paragraph", Paragraph),
        ("ViewChunk", ViewChunk),
        ("ChapterView", ChapterView),
        ("Character", Character),
        ("PositionBody", PositionBody),
        ("VoiceBody", VoiceBody),
        ("AssignSpeakerBody", AssignSpeakerBody),
        ("RenameCharacterBody", RenameCharacterBody),
        ("AssignedVoice", AssignedVoice),
        ("AutoAssignResult", AutoAssignResult),
        ("MappingPendingItem", MappingPendingItem),
        ("OkResponse", OkResponse),
    ),
    "analysis": (
        ("AnalysisStatus", AnalysisStatus),
        ("AnalysisStatusEvent", AnalysisStatusEvent),
        ("AnalysisStartResponse", AnalysisStartResponse),
        ("AnalysisProgressEvent", AnalysisProgressEvent),
        ("AnalysisDoneEvent", AnalysisDoneEvent),
        ("StartAnalysisBody", StartAnalysisBody),
        ("ReanalyzeBody", ReanalyzeBody),
    ),
    "playback": (
        ("PlaybackSnapshot", PlaybackSnapshot),
        ("PlaybackEventEnvelope", PlaybackEventEnvelope),
        ("AckResult", AckResult),
        ("AudioPreviewBody", AudioPreviewBody),
        ("AudioPreviewResult", AudioPreviewResult),
        ("PlaybackPlayEvent", PlaybackPlayEvent),
        ("PlaybackIndexEvent", PlaybackIndexEvent),
        ("PlaybackChunkChangedEvent", PlaybackChunkChangedEvent),
        ("PlaybackProgressEvent", PlaybackProgressEvent),
        ("PlaybackStateEvent", PlaybackStateEvent),
        ("PlaybackErrorEvent", PlaybackErrorEvent),
        ("PlaybackPlanInvalidatedEvent", PlaybackPlanInvalidatedEvent),
        ("AudioPendingResponse", AudioPendingResponse),
        ("TakeoverBody", TakeoverBody),
        ("PlaybackLoadBody", PlaybackLoadBody),
        ("PlaybackPlayBody", PlaybackPlayBody),
        ("PlaybackSeekBody", PlaybackSeekBody),
        ("PlaybackSpeedBody", PlaybackSpeedBody),
        ("PlaybackVolumeBody", PlaybackVolumeBody),
        ("PlaybackAckBody", PlaybackAckBody),
    ),
    "settings": (
        ("SettingsView", SettingsView),
        ("SettingsBody", SettingsBody),
        ("RejectedSetting", RejectedSetting),
        ("SettingsPatchResult", SettingsPatchResult),
        ("LlmTestBody", LlmTestBody),
        ("LlmTestResponse", LlmTestResponse),
        ("DriverSummary", DriverSummary),
        ("VoiceDriversResponse", VoiceDriversResponse),
        ("VoiceInfo", VoiceInfo),
        ("DriverVoicesResponse", DriverVoicesResponse),
        ("CacheInfo", CacheInfo),
        ("CacheClearResponse", CacheClearResponse),
        ("HealthResponse", HealthResponse),
        ("ContractInfo", ContractInfo),
    ),
    "studio": (
        ("StudioEmotion", StudioEmotion),
        ("StudioInlineTag", StudioInlineTag),
        ("StudioLineParams", StudioLineParams),
        ("StudioRole", StudioRole),
        ("StudioLine", StudioLine),
        ("StudioProjectSummary", StudioProjectSummary),
        ("StudioProjectList", StudioProjectList),
        ("StudioProjectDetail", StudioProjectDetail),
        ("StudioProjectCreateBody", StudioProjectCreateBody),
        ("StudioProjectPatchBody", StudioProjectPatchBody),
        ("StudioSplitBody", StudioSplitBody),
        ("StudioRoleCreateBody", StudioRoleCreateBody),
        ("StudioRolePatchBody", StudioRolePatchBody),
        ("StudioLinePatchBody", StudioLinePatchBody),
        ("StudioRenderBody", StudioRenderBody),
        ("StudioTake", StudioTake),
        ("StudioLineTakesResponse", StudioLineTakesResponse),
        ("StudioRenderProjectBody", StudioRenderProjectBody),
        ("StudioJobAccepted", StudioJobAccepted),
        ("StudioJobError", StudioJobError),
        ("StudioJob", StudioJob),
        ("StudioExportBody", StudioExportBody),
        ("StudioTimelineLine", StudioTimelineLine),
        ("StudioTimeline", StudioTimeline),
        ("StudioExport", StudioExport),
        ("StudioEmotionTagGroup", StudioEmotionTagGroup),
        ("StudioEmotionTagsResponse", StudioEmotionTagsResponse),
        ("StudioLabelBody", StudioLabelBody),
        ("StudioLabelFailure", StudioLabelFailure),
        ("StudioLabelResult", StudioLabelResult),
        ("StudioSample", StudioSample),
        ("StudioSamplesResponse", StudioSamplesResponse),
        ("StudioDesignSamplesBody", StudioDesignSamplesBody),
        ("StudioSelectSampleBody", StudioSelectSampleBody),
        ("StudioUploadSampleBody", StudioUploadSampleBody),
        ("StudioCacheClearResult", StudioCacheClearResult),
    ),
    "events": (("SseEventPayloads", SseEventPayloads),),
}

GROUPS: tuple[str, ...] = tuple(GROUP_MODELS)


@lru_cache(maxsize=1)
def _document_model() -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for group, models in GROUP_MODELS.items():
        for name, model in models:
            fields[f"{group}_{name}"] = (model, ...)
    return create_model(
        "ContractDocument",
        __config__=ConfigDict(title="ContractDocument"),
        **fields,
    )


@lru_cache(maxsize=1)
def contract_schema() -> dict[str, Any]:
    """完整 JSON Schema（$defs 覆盖全部 DTO 与事件载荷）。"""
    return _document_model().model_json_schema()


@lru_cache(maxsize=1)
def schema_digest() -> str:
    """$defs 的稳定哈希（16 位十六进制）。"""
    defs = contract_schema().get("$defs", {})
    payload = json.dumps(defs, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]