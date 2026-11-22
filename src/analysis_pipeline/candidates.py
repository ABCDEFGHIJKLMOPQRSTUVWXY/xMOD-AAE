# -*- coding: utf-8 -*-
"""候选计算与发布的契约（P1-03）。

一次 chunk 的分析拆成两段：

1. compute_chunk —— 调模型、解析、预览角色、校验；**不写任何表**。
   产出 PreparedChunk，里面保留原始候选（raw / candidate / issues），
   所以「模型输出有问题」这件事可以被诊断，而不是被提前过滤掉再宣称完整覆盖。
2. publish_chunk —— 只消费 PreparedChunk；正式角色 ID 到这一步才分配。

这样「校验前写业务数据」的路径就断了：候选再差，也只能进 attempt 或被拒绝，
不会先污染 segments / scenes / characters。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from analysis_pipeline.models import AnalysisResult, SceneInfo
from analysis_pipeline.validator import ValidationResult


@dataclass
class StageRecord:
    """一次 chunk 的阶段记录；由发布阶段落 processing_history。"""

    stage: str
    status: str = "done"
    error_message: str = ""


@dataclass
class ResolutionPreview:
    """角色解析的预览结果：此时还没有正式 character_id（除非本来就有）。"""

    segment_id: str
    speaker_name: str
    confidence: float
    character_id: int | None = None
    canonical_name: str = ""
    needs_creation: bool = False
    skipped_manual: bool = False
    reason: str = ""


@dataclass
class PreparedChunk:
    """compute_chunk 的产物：发布的唯一输入。"""

    chunk_id: str
    book_id: str
    sequence: int
    candidate: AnalysisResult
    raw: dict | None
    validation: ValidationResult
    previews: list[ResolutionPreview] = field(default_factory=list)
    scenes: list[SceneInfo] = field(default_factory=list)
    stages: list[StageRecord] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    resolution_context: Any = None
    chunk: Any = None
    context: Any = None
    analyzer_version: str = ""
    manual_revision: int = 0
    #: 本次请求的预算明细、估算/实测 token、尝试次数、计划指纹（P2-04）。
    metadata: dict = field(default_factory=dict)
    #: 完整输入指纹（P2-06）：文本 + 人工修订 + 修订 + 计划 + 计划指纹。
    input_fingerprint: str = ""
    outcome: Any = None

    @property
    def publishable(self) -> bool:
        """只有 ok / low_confidence 可以发布；failed 不改变有效结果。"""
        return self.validation.status in ("ok", "low_confidence")

    def planned_new_names(self) -> set[str]:
        return {p.speaker_name for p in self.previews if p.needs_creation}

    def publishable_attributions(self) -> list[ResolutionPreview]:
        return [
            p
            for p in self.previews
            if not p.skipped_manual and p.reason != "missing_segment"
        ]
