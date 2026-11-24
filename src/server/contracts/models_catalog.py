# -*- coding: utf-8 -*-
"""契约 DTO：阅读/纠错组（books、chapters、reader、characters）。

字段名即**线上字段名**（camelCase 与 snake_case 混用是历史事实，P3-01 冻结
不改名：改名属破坏性变更）。字段顺序与现有响应一致，只增不改。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Book(BaseModel):
    """书架条目（books 行 → API 形状，position 拆成 chapterIndex/chunkIndex）。"""

    model_config = ConfigDict(title="Book")

    id: str
    title: str
    filepath: str
    chapterIndex: int
    chunkIndex: int
    createdAt: str | None
    #: 读侧修订（P3-03）：显示“现在按哪个修订在读”，换修订会变。
    revisionId: str | None
    revisionKind: str
    #: 原 TXT 是否还在（规范修订的书不依赖原文，但状态仍要可见）。
    sourceMissing: bool
    #: 该书最近一次分析任务的阶段（P4-03 书架用）：null = 从未分析。
    #: 取值：queued/running/cancelling/completed/partial/failed/cancelled/interrupted。
    analysisState: str | None = None


class ChapterListItem(BaseModel):
    model_config = ConfigDict(title="ChapterListItem")

    index: int
    title: str


class ChapterListResponse(BaseModel):
    model_config = ConfigDict(title="ChapterListResponse")

    bookId: str
    totalChapters: int
    chapterIndex: int
    revisionId: str | None
    revisionKind: str
    chapters: list[ChapterListItem]


class ParagraphSegment(BaseModel):
    """段内相对坐标（码点）；kind 决定 speaker 是否可能为空。"""

    model_config = ConfigDict(title="ParagraphSegment")

    start: int
    end: int
    kind: Literal["dialogue", "narration"]
    speaker: str | None
    speakerId: int | None
    #: 归属来源（P4-05）："manual"=人工指定、"ai"=模型推断、null=无归属/旁白。
    #: 阅读页据此显示「人工/AI/未知（低置信度）」。
    speakerSource: str | None = None


class Paragraph(BaseModel):
    model_config = ConfigDict(title="Paragraph")

    paraIndex: int
    text: str
    segments: list[ParagraphSegment]


class ViewChunk(BaseModel):
    """TTS 切句（段内相对坐标）+ 该句音色归属。"""

    model_config = ConfigDict(title="ViewChunk")

    index: int
    paraIndex: int
    start: int
    end: int
    text: str
    driver: str
    voiceId: str
    voiceParams: dict[str, Any] | None


class ChapterView(BaseModel):
    """章节视图（黄金契约：docs/contracts/fixtures/chapter_view.v1.json）。"""

    model_config = ConfigDict(title="ChapterView")

    bookId: str
    chapterIndex: int
    title: str
    totalChapters: int
    revisionId: str | None
    revisionKind: str
    paragraphs: list[Paragraph]
    chunks: list[ViewChunk]


class Character(BaseModel):
    """角色行（SELECT * FROM characters 的线上形状）。

    含 profile_json 等前端未消费字段：冻结的是**后端真实输出**，前端可只读
    其中一部分。
    """

    model_config = ConfigDict(title="Character")

    id: int
    book_id: str
    name: str
    gender: str
    age_group: str
    personality: list[str]
    role_type: str
    speaking_style: str
    summary: str
    voice_id: str
    profile_json: str
    created_at: str | None
    driver: str | None
    voice_params: dict[str, Any] | None
    canonical_name: str | None
    first_seen: str | None
    last_seen: str | None
    appearance_count: int
    status: str | None
    pinned: int
    #: 别名列表（P4-06）：来自 character_aliases，只增字段。
    aliases: list[str] = Field(default_factory=list)


class PositionBody(BaseModel):
    """PUT /api/books/{id}/position 请求体。"""

    model_config = ConfigDict(title="PositionBody")

    chapterIndex: int = Field(ge=0)
    chunkIndex: int = Field(ge=0)


class VoiceBody(BaseModel):
    """PUT /api/books/{id}/characters/{cid}/voice 请求体。"""

    model_config = ConfigDict(title="VoiceBody")

    driver: str
    voiceId: str
    voiceParams: dict[str, Any] | None = None


class AssignSpeakerBody(BaseModel):
    """POST /api/books/{id}/segments/{sid}/speaker 请求体。"""

    model_config = ConfigDict(title="AssignSpeakerBody")

    mode: Literal["character", "new", "clear"]
    characterId: int | None = None
    name: str | None = None


class RenameCharacterBody(BaseModel):
    """PUT /api/books/{id}/characters/{cid}/name 请求体。"""

    model_config = ConfigDict(title="RenameCharacterBody")

    name: str


class AssignedVoice(BaseModel):
    model_config = ConfigDict(title="AssignedVoice")

    characterId: int
    voiceId: str


class AutoAssignResult(BaseModel):
    """POST /api/books/{id}/characters/auto-assign 的响应：只填未配音角色。"""

    model_config = ConfigDict(title="AutoAssignResult")

    assigned: list[AssignedVoice]
    skipped: int


class MappingPendingItem(BaseModel):
    """迁移映射待确认项（P4-06）：歧义/无候选的旧坐标，不隐藏。"""

    model_config = ConfigDict(title="MappingPendingItem")

    id: int
    kind: str
    fromRef: str
    chapterIndex: int | None = None
    paraIndex: int | None = None
    spanIndex: int | None = None
    candidates: list[str] = Field(default_factory=list)
    reason: str
    toRevisionId: str
    createdAt: str | None = None


class OkResponse(BaseModel):
    """通用成功信封（不返回实体的写操作）。"""

    model_config = ConfigDict(title="OkResponse")

    ok: bool
