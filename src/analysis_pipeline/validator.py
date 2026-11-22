# -*- coding: utf-8 -*-
"""Validation（参考文档 §16 五级校验）。

  1. JSON/结构：合法 JSON、字段完整、类型正确
  2. Speaker 语义：speaker_id 存在、新角色声明、场景冲突
  3. Character 语义：无依据新建、alias 冲突、ID 稳定
  4. Dialogue 覆盖：每段有结果、无重复/遗漏、无伪造 segment_id
  5. State 冲突：事件/事实/更新与已有知识冲突（基础版）

结果分三档（§15/§16）：
  ok            全部通过
  low_confidence 低置信度/未解析，结果仍入库供局部重分析
  failed        硬失败（结构/覆盖/伪造），结果不入正式知识库

失败与低置信度均记录到 processing_history；Validation Failure Rate
计入评估指标（§30）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from analysis_pipeline.models import AnalysisResult
from analysis_pipeline.resolution import is_full_name, is_title
from storage.repository import AnalysisRepository

_UNRESOLVED_RATIO_LIMIT = 0.3


@dataclass
class ValidationResult:
    status: str = "ok"  # ok | low_confidence | failed
    issues: list[str] = field(default_factory=list)
    confidence: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def failed(self) -> bool:
        return self.status == "failed"


class Validator:
    def __init__(
        self,
        repo: AnalysisRepository,
        book_id: str,
        confidence_threshold: float = 0.8,
    ):
        self.repo = repo
        self.book_id = book_id
        self.confidence_threshold = confidence_threshold

    def validate(
        self,
        known_segment_ids: set[str],
        raw: dict | None,
        result: AnalysisResult,
        planned_new_names: set[str] | None = None,
    ) -> ValidationResult:
        """对单个 chunk 的分析结果执行五级校验。

        planned_new_names：发布阶段才会创建的角色名（P1-03 的候选阶段）。它们
        此刻还没有 character_id，但不算「未归属」，否则新建角色会把整块拖进
        low_confidence。
        """
        planned_new_names = planned_new_names or set()
        issues: list[str] = []
        hard_failed = False

        # ── 1. JSON / 结构 ────────────────────────────────────────
        if raw is None:
            return ValidationResult(
                status="failed",
                issues=["JSON 解析失败或为空"],
                confidence=0.0,
            )
        if not raw.get("block_summary", "").strip():
            issues.append("block_summary 缺失")

        assigned_ids: list[str] = []
        for assignment in result.dialogues:
            if not assignment.segment_id:
                issues.append("存在缺 segment_id 的对白")
                hard_failed = True
                continue
            if assignment.segment_id not in known_segment_ids:
                issues.append(f"伪造 segment_id: {assignment.segment_id}")
                hard_failed = True
                continue
            if assignment.segment_id in assigned_ids:
                issues.append(f"重复 segment_id: {assignment.segment_id}")
                hard_failed = True
            assigned_ids.append(assignment.segment_id)
            if not assignment.speaker_name.strip():
                issues.append(f"{assignment.segment_id} 缺 speaker_name")
                hard_failed = True
            if not 0.0 <= assignment.confidence <= 1.0:
                issues.append(f"{assignment.segment_id} confidence 越界")
                hard_failed = True

        # ── 4. Dialogue 覆盖：每段有结果，无遗漏 ──────────────────
        covered = set(assigned_ids)
        for seg_id in sorted(known_segment_ids - covered):
            issues.append(f"覆盖缺失: {seg_id}")
            hard_failed = True

        # ── 3. Character 语义 ─────────────────────────────────────
        for new_char in result.new_characters:
            if is_title(new_char.name) or not is_full_name(new_char.name):
                issues.append(f"无依据新角色（称呼/非全名）: {new_char.name}")
            if self.repo.get_character_by_name(self.book_id, new_char.name):
                issues.append(f"新角色声明重复（已存在）: {new_char.name}")

        # 同一 speaker_name → 同一 speaker_id（ID 稳定）
        name_to_id: dict[str, int] = {}
        for assignment in result.dialogues:
            if assignment.speaker_id is None:
                continue
            prev = name_to_id.get(assignment.speaker_name)
            if prev is not None and prev != assignment.speaker_id:
                issues.append(
                    f"ID 不稳定: {assignment.speaker_name} → "
                    f"{prev} 与 {assignment.speaker_id}"
                )
            name_to_id[assignment.speaker_name] = assignment.speaker_id

        # ── 2. Speaker 语义 ───────────────────────────────────────
        unresolved = 0
        low_conf = 0
        total = max(len(result.dialogues), 1)
        for assignment in result.dialogues:
            if assignment.speaker_id is None:
                if assignment.speaker_name in planned_new_names:
                    if assignment.confidence < self.confidence_threshold:
                        low_conf += 1
                    continue
                unresolved += 1
                name = assignment.speaker_name
                if is_full_name(name) and assignment.confidence < self.confidence_threshold:
                    issues.append(
                        f"{assignment.segment_id}: 低置信度未归属 "
                        f"({name} {assignment.confidence:.2f})"
                    )
                continue
            if assignment.confidence < self.confidence_threshold:
                low_conf += 1
            char = self.repo.get_character(assignment.speaker_id)
            if char is None:
                issues.append(
                    f"{assignment.segment_id}: speaker_id 不存在 "
                    f"({assignment.speaker_id})"
                )
                hard_failed = True

        # ── 5. State 冲突（基础版）────────────────────────────────
        for update in result.character_updates or []:
            name = str(update.get("name", ""))
            if name and not self.repo.get_character_by_name(self.book_id, name):
                issues.append(f"character_updates 引用未知角色: {name}")

        # ── 定级 ──────────────────────────────────────────────────
        avg_conf = (
            sum(a.confidence for a in result.dialogues) / len(result.dialogues)
            if result.dialogues
            else 0.0
        )
        if hard_failed:
            status = "failed"
        elif avg_conf < self.confidence_threshold or (
            unresolved / total > _UNRESOLVED_RATIO_LIMIT
        ):
            status = "low_confidence"
        else:
            status = "ok"
        return ValidationResult(
            status=status,
            issues=issues,
            confidence=round(avg_conf, 4),
        )
