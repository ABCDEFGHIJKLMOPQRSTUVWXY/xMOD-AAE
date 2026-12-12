# -*- coding: utf-8 -*-
"""V2 分析流水线编排（参考文档 §7）。

M4：chapter → scene → chunk → context → analyzer → resolution → 落库。
M5-M8 逐步接入 validator / state_manager / memory_manager。
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace

from analysis_pipeline import budget as budget_module
from analysis_pipeline import convergence as convergence_policy
from analysis_pipeline import reuse as reuse_policy
from analysis_pipeline import scene_detector
from analysis_pipeline.analyzer import (
    ANALYZER_VERSION,
    PROMPT_VERSION,
    Analyzer,
    ExtractionFlags,
    build_analysis_prompt,
)
from analysis_pipeline.budget import estimate_tokens
from analysis_pipeline.candidates import (
    PreparedChunk,
    ResolutionPreview,
    StageRecord,
)
from analysis_pipeline.chunk_builder import ParagraphUnit, build_chunks
from analysis_pipeline.models import (
    AnalysisChunk,
    AnalysisResult,
    ContextWindow,
    NewCharacter,
    SceneInfo,
    SpeakerAssignment,
)
from analysis_pipeline.resolution import (
    CharacterResolver,
    ResolutionContext,
)
from analysis_pipeline.state_manager import StateManager
from analysis_pipeline.validator import ValidationResult, Validator
from storage.repository import AnalysisRepository


@dataclass
class MarkedDialogue:
    """注入标记的对话（程序生成 segment_id，供 LLM 引用）。"""

    segment_id: str
    text: str


@dataclass
class ChunkInputs:
    """一块的模型输入与解析上下文（纯读快照，P6-01 复用同一份取数）。"""

    context: ContextWindow
    marked_text: str
    dialogue_list: list[MarkedDialogue]
    segment_list: list[dict]
    manual: list[str]
    resolution: ResolutionContext


def _identity_rows(rows: list[dict] | None) -> list[list]:
    """角色行只留与「能不能匹配到同一个人」有关的列。"""
    return [
        [
            row.get("id"),
            row.get("name"),
            row.get("canonical_name"),
            row.get("role_type"),
        ]
        for row in rows or []
    ]


def build_marked_text(
    chunk_text: str,
    paragraphs: list[dict],
) -> tuple[str, list[MarkedDialogue]]:
    """在 chunk 正文中注入【对话N】标记，返回 (marked_text, 对白清单)。

    Args:
        paragraphs: chunk 内段落 [{"rel_start", "rel_end",
            "segments": [{"rel_start", "rel_end", "text", "is_dialogue",
                          "segment_id"}]}]，偏移相对 chunk 文本。
    """
    marked = ""
    cursor = 0
    dialogue_list: list[MarkedDialogue] = []
    number = 1
    for para in sorted(paragraphs, key=lambda p: p["rel_start"]):
        if para["rel_start"] > cursor:
            marked += chunk_text[cursor : para["rel_start"]]
            cursor = para["rel_start"]
        for seg in sorted(para["segments"], key=lambda s: s["rel_start"]):
            if not seg["is_dialogue"]:
                continue
            if seg["rel_start"] > cursor:
                marked += chunk_text[cursor : seg["rel_start"]]
                cursor = seg["rel_start"]
            excerpt = chunk_text[seg["rel_start"] : seg["rel_end"]]
            marked += f"【对话{number}】{excerpt}【/对话】"
            dialogue_list.append(
                MarkedDialogue(segment_id=seg["segment_id"], text=seg["text"])
            )
            cursor = seg["rel_end"]
            number += 1
    if cursor < len(chunk_text):
        marked += chunk_text[cursor:]
    return marked, dialogue_list


class AnalysisPipeline:
    """V2 分析流水线门面（UI 层经 analysis_service 调用）。"""

    def __init__(
        self,
        repo: AnalysisRepository,
        call_llm=None,
        chunk_target_size: int = 5000,
        chunk_min_size: int = 3000,
        chunk_max_size: int = 6500,
        overlap_size: int = 500,
        scene_confidence_threshold: float = 0.6,
        timeout_sec: float = 120.0,
        create_threshold: float = 0.8,
        plan_config: dict | None = None,
        extraction: "ExtractionFlags | None" = None,
    ):
        self.repo = repo
        self.chunk_target_size = chunk_target_size
        self.chunk_min_size = chunk_min_size
        self.chunk_max_size = chunk_max_size
        self.overlap_size = overlap_size
        self.scene_confidence_threshold = scene_confidence_threshold
        self.create_threshold = create_threshold
        #: 切块/预算/模型/提示词的全集；变化即换计划（P2-04）。
        self.plan_config = dict(plan_config or {})
        self.plan_fingerprint = (
            budget_module.plan_fingerprint(self.plan_config) if self.plan_config else ""
        )
        # P6-03：高级知识抽取的逐项开关（默认全开＝改造前行为）。
        self.extraction = extraction or ExtractionFlags()
        self.analyzer = Analyzer(
            call_llm or (lambda *a, **k: None),
            timeout_sec=timeout_sec,
            extraction=self.extraction,
        )
        # 最近一次 build_chunks 的规则场景边界（run_chunk 用来回填
        # scenes.confidence，避免该字段恒为 0.0）。
        self._scene_boundaries: list = []

    # ── M2：构建 AnalysisChunk 列表 ────────────────────────────────
    def build_chunks(self, book_id: str) -> list[AnalysisChunk]:
        """串起 chapter → scene → chunk（书籍结构须先 sync 落库）。

        chunk.chapter_id 校正为 chapters 表真实行 id（供外键引用）。
        """
        segments = self.repo.get_segments(book_id)
        paragraphs = _segments_to_paragraphs(segments)
        boundaries = scene_detector.detect(paragraphs)
        self._scene_boundaries = boundaries
        chunks = build_chunks(
            paragraphs,
            boundaries,
            book_id=book_id,
            target=self.chunk_target_size,
            min_size=self.chunk_min_size,
            max_size=self.chunk_max_size,
            scene_confidence_threshold=self.scene_confidence_threshold,
        )
        chapter_ids = {
            c["chapter_index"]: c["id"] for c in self.repo.get_chapters(book_id)
        }
        for chunk in chunks:
            chunk.chapter_id = chapter_ids.get(
                chunk.chapter_index, chunk.chapter_id
            )
        return chunks

    # ── M4：单个 Chunk 的端到端分析 ────────────────────────────────
    def _prepare_inputs(self, chunk: AnalysisChunk, context) -> ChunkInputs:
        """组装本块的模型输入与解析上下文（**纯读**：不调模型、不写表）。

        compute_chunk 与 prompt_signature 共用：前者拿去调模型，后者给收敛判定
        比对「下一块会不会读到不一样的东西」（P6-01）。
        """
        book_id = chunk.book_id
        dialogue_rows = self.repo.dialogue_segments_starting_in(
            book_id, chunk.global_start, chunk.global_end
        )
        paragraphs = self._chunk_paragraphs(chunk, dialogue_rows)
        marked_text, dialogue_list = build_marked_text(chunk.text, paragraphs)
        segment_list = [
            {"segment_id": d.segment_id, "text": d.text} for d in dialogue_list
        ]
        # 人工指定角色：注入提示词（LLM 必须保持），且后续不覆盖
        manual = self._manual_attributions(dialogue_rows)
        if manual:
            context = replace(context, manual_attributions=manual)
            if context.budget:
                # 人工约束是提示词里的必要部分：追加后必须仍在预算内（P2-04）。
                budget_module.assert_request_fits(
                    context.budget,
                    estimate_tokens(
                        "\n".join(manual),
                        float(context.budget.get("token_per_char", 1.0)),
                    ),
                )
        return ChunkInputs(
            context=context,
            marked_text=marked_text,
            dialogue_list=dialogue_list,
            segment_list=segment_list,
            manual=manual,
            resolution=self._build_resolution_context(chunk, context),
        )

    def prompt_signature(self, chunk: AnalysisChunk, context) -> str:
        """下游块的输入指纹（P6-01 收敛判定用，纯读）。

        覆盖三样东西：真实提示词、解析上下文（最近说话人/活跃角色/在场角色）、
        全书角色别名身份投影。任一变化都不收敛。
        """
        inputs = self._prepare_inputs(chunk, context)
        payload = {
            "prompt": build_analysis_prompt(
                inputs.context, inputs.marked_text, inputs.segment_list
            ),
            "recent_speakers": list(inputs.resolution.recent_speakers),
            "scene_characters": _identity_rows(inputs.resolution.scene_characters),
            "active_characters": _identity_rows(inputs.resolution.active_characters),
            "identity": convergence_policy.identity_projection(
                self.repo, chunk.book_id
            ),
        }
        return convergence_policy.signature(payload)

    def compute_chunk(self, chunk: AnalysisChunk, context) -> PreparedChunk:
        """调模型 + 解析 + 预览角色 + 校验；**不写任何表**（P1-03）。

        唯一的副作用是 LLM 调用本身；它发生在任何事务之外。
        """
        book_id = chunk.book_id
        stages: list[StageRecord] = []
        issues: list[str] = []
        inputs = self._prepare_inputs(chunk, context)
        context = inputs.context
        dialogue_list = inputs.dialogue_list
        manual = inputs.manual

        raw = self.analyzer.analyze_chunk(
            context, inputs.marked_text, inputs.segment_list
        )
        stages.append(StageRecord("analyze"))

        result = self._parse_result(chunk, raw, dialogue_list)
        resolver = CharacterResolver(
            self.repo, book_id, create_threshold=self.create_threshold
        )
        res_ctx = inputs.resolution
        offered = {c.prompt_id: c for c in context.active_characters}
        suggested_ids = {
            item["segment_id"]: offered[item["speaker_id"]].character_id
            for item in (raw or {}).get("dialogues", [])
            if item["speaker_id"] in offered
        }

        previews: list[ResolutionPreview] = []
        for assignment in result.dialogues:
            seg_row = self.repo.resolve_segment(book_id, assignment.segment_id)
            if seg_row is None:
                previews.append(
                    ResolutionPreview(
                        segment_id=assignment.segment_id,
                        speaker_name=assignment.speaker_name,
                        confidence=assignment.confidence,
                        reason="missing_segment",
                    )
                )
                continue
            if (seg_row.get("speaker_source") or "") == "manual":
                assignment.speaker_id = seg_row.get("speaker_id")
                char = (
                    self.repo.get_character(assignment.speaker_id)
                    if assignment.speaker_id is not None
                    else None
                )
                assignment.speaker_name = (
                    (char.get("canonical_name") or char["name"]) if char else "旁白"
                )
                assignment.confidence = 1.0
                previews.append(
                    ResolutionPreview(
                        segment_id=assignment.segment_id,
                        speaker_name=assignment.speaker_name,
                        confidence=assignment.confidence,
                        skipped_manual=True,
                        reason="manual",
                    )
                )
                continue
            cid, canonical, needs_creation, reason = resolver.preview(
                assignment.speaker_name,
                result.new_characters,
                confidence=assignment.confidence,
                context=res_ctx,
                preferred_id=suggested_ids.get(assignment.segment_id),
            )
            if cid is not None:
                # 已存在的角色可以在候选阶段就回填 ID；新建必须留到发布
                assignment.speaker_id = cid
                assignment.speaker_name = canonical
            elif reason in ("speaker_id_conflict", "ambiguous_alias"):
                issues.append(
                    f"{assignment.segment_id}: 角色标识或称呼存在歧义（{assignment.speaker_name}）"
                )
                assignment.speaker_name = "未知"
                assignment.confidence = 0.0
            previews.append(
                ResolutionPreview(
                    segment_id=assignment.segment_id,
                    speaker_name=assignment.speaker_name,
                    confidence=assignment.confidence,
                    character_id=cid,
                    canonical_name=canonical,
                    needs_creation=needs_creation,
                    reason=reason,
                )
            )
        stages.append(StageRecord("resolve"))

        scenes: list[SceneInfo] = []
        for scene in result.scenes:
            scene.book_id = book_id
            scene.chapter_id = chunk.chapter_id
            scene.chapter_index = chunk.chapter_index
            scene.characters = [offered[name].name if name in offered else name for name in scene.characters]
            scenes.append(scene)

        identity = self.repo.get_book_identity(book_id) or {}
        manual_revision = self.repo.get_manual_revision(book_id)
        input_fingerprint = reuse_policy.expected_fingerprint(
            chunk,
            revision_id=identity.get("current_revision_id") or "",
            chunk_plan_id=identity.get("current_chunk_plan_id") or "",
            plan_fingerprint=self.plan_fingerprint,
            manual_revision=manual_revision,
        )

        prepared = PreparedChunk(
            chunk_id=chunk.chunk_id,
            book_id=book_id,
            sequence=chunk.sequence,
            candidate=result,
            raw=raw,
            validation=ValidationResult(),
            previews=previews,
            scenes=scenes,
            stages=stages,
            issues=issues,
            resolution_context=res_ctx,
            chunk=chunk,
            context=context,
            analyzer_version=f"{ANALYZER_VERSION}/{PROMPT_VERSION}",
            manual_revision=manual_revision,
            input_fingerprint=input_fingerprint,
            metadata={
                "budget": context.budget or {},
                "estimated_prompt_tokens": (context.budget or {}).get(
                    "estimated_prompt_tokens", 0
                ),
                "actual_usage": self.analyzer.last_usage,
                "attempts": self.analyzer.last_attempts,
                "plan_fingerprint": self.plan_fingerprint,
                "manual_attribution_count": len(manual),
            },
        )

        validation = Validator(
            self.repo, book_id, confidence_threshold=self.create_threshold
        ).validate(
            {d.segment_id for d in dialogue_list},
            raw,
            result,
            planned_new_names=prepared.planned_new_names(),
        )
        prepared.validation = validation
        if validation.issues:
            prepared.issues.extend(validation.issues)
        prepared.stages.append(
            StageRecord(
                "validate",
                status="failed" if validation.failed else "done",
                error_message="; ".join(validation.issues[:20]),
            )
        )
        return prepared

    def _apply_writes(
        self,
        prepared: PreparedChunk,
        version_id: int | None = None,
        safe_projection: bool = False,
        revision_id: str = "",
        chunk_plan_id: str = "",
        attempt_id: int | None = None,
    ) -> None:
        """事务内的业务写入（由 storage.publishing.publish_prepared 调用）。

        这里不能自己提交；失败由外层事务整体回滚。清派生行也从「分析前」挪到了
        这里——失败不会再把上一次成功的结果抹掉（P1-07）。
        """
        book_id = prepared.book_id
        chunk = prepared.chunk
        result = prepared.candidate

        # P6-03：禁用项在发布边界再丢一次——不依赖上游是否已经屏蔽，
        # 也不让「模型不听话」的字段进入结果投影与知识库。
        for field_name in self.extraction.disabled_fields():
            setattr(result, field_name, [])

        # 本 chunk 的派生行：先清后写，同一个事务。
        # analysis_results 不清：它是按版本追加的历史，读取走「最新一条」（P1-07）。
        self.repo.clear_scene_characters_for_range(
            book_id, chunk.global_start, chunk.global_end
        )
        self.repo.clear_scenes_for_range(book_id, chunk.global_start, chunk.global_end)
        self.repo.clear_narrative_state(book_id, prepared.chunk_id)

        for scene in prepared.scenes:
            scene.scene_id = self.repo.save_scene(scene)
            if scene.scene_id is not None:
                self.repo.replace_scene_characters(
                    scene.scene_id, list(scene.characters or [])
                )

        resolver = CharacterResolver(
            self.repo, book_id, create_threshold=self.create_threshold
        )
        assignments = {assignment.segment_id: assignment for assignment in result.dialogues}
        scene_id_for_chunk: int | None = None
        for preview in prepared.publishable_attributions():
            seg_row = self.repo.resolve_segment(book_id, preview.segment_id)
            if seg_row is None:
                continue
            if (seg_row.get("speaker_source") or "") == "manual":
                # 人工修正永远赢：事务里再确认一次，迟到的模型结果不覆盖
                continue
            cid = preview.character_id
            if cid is None and preview.needs_creation and not safe_projection:
                cid, canonical = resolver.resolve(
                    preview.speaker_name,
                    result.new_characters,
                    first_seen=str(prepared.sequence),
                    confidence=preview.confidence,
                    context=prepared.resolution_context,
                    first_seen_chapter=chunk.chapter_index,
                )
                if cid is not None:
                    assignment = assignments[preview.segment_id]
                    assignment.speaker_id = cid
                    assignment.speaker_name = canonical
            if scene_id_for_chunk is None:
                scene_row = self.repo.get_scene_by_offset(
                    book_id, seg_row["global_start"]
                )
                if scene_row is not None:
                    scene_id_for_chunk = scene_row["id"]
            self.repo.update_segment_attribution(
                seg_row["id"], cid, scene_id_for_chunk
            )

        for scene in prepared.scenes:
            if scene.scene_id is not None:
                self.repo.link_scene_characters(scene.scene_id, book_id)

        self.repo.save_analysis_result(
            book_id,
            prepared.chunk_id,
            result,
            status=prepared.validation.status,
            confidence=prepared.validation.confidence,
            version_id=version_id,
        )

        state_manager = StateManager(self.repo, book_id)
        if not safe_projection:
            # low_confidence 不把不确定的关系/记忆提升为确定知识
            state_manager.apply_result_to_kb(
                chunk,
                result,
                revision_id=revision_id,
                chunk_plan_id=chunk_plan_id,
                attempt_id=attempt_id,
            )
        new_state = state_manager.update(chunk, prepared.context, result)
        state_manager.persist(prepared.chunk_id, new_state)

        if revision_id and chunk_plan_id:
            # 新结果发布后该块的 stale 标记消失（旧结果已被替换）。
            from storage import revisions as revision_store

            revision_store.clear_stale_chunk(
                self.repo._connect(),
                book_id,
                revision_id,
                chunk_plan_id,
                prepared.chunk_id,
            )

    def publish_chunk(self, prepared: PreparedChunk, version_id: int | None = None, baseline=None):
        """单块原子发布（P1-06）：一个事务，基线在事务内复核。"""
        from storage.publishing import PublishBaseline, publish_prepared

        if baseline is None:
            baseline = PublishBaseline(
                manual_revision=self.repo.get_manual_revision(prepared.book_id)
            )
        prepared.manual_revision = baseline.manual_revision or 0
        outcome = publish_prepared(
            self.repo,
            prepared,
            lambda target, **kwargs: self._apply_writes(target, version_id, **kwargs),
            baseline,
        )
        prepared.outcome = outcome
        return outcome

    def run_chunk(
        self,
        chunk: AnalysisChunk,
        context,
        version_id: int | None = None,
        job_context: dict | None = None,
    ) -> AnalysisResult:
        """compute + publish：先算候选（零写入），再单事务发布。

        job_context 带 job_id / cancel_seq / manual_revision 等基线：基线在提交
        前复核，取消已确认或人工改过就不发布（抛 PublishStale，由调用方停下）。
        """
        from storage.publishing import PublishBaseline, PublishStale

        try:
            prepared = self.compute_chunk(chunk, context)
        except Exception as exc:
            handle = self.repo.start_stage(chunk.book_id, chunk.chunk_id, "analyze")
            self.repo.finish_stage(handle, "failed", str(exc))
            raise

        baseline = None
        if job_context:
            baseline = PublishBaseline(
                job_id=job_context.get("job_id"),
                cancel_seq=int(job_context.get("cancel_seq") or 0),
                manual_revision=job_context.get("manual_revision"),
                revision_id=job_context.get("revision_id"),
                chunk_plan_id=job_context.get("chunk_plan_id"),
            )
        outcome = self.publish_chunk(prepared, version_id=version_id, baseline=baseline)
        if outcome.stale:
            raise PublishStale(outcome.reason, prepared.chunk_id)
        if not outcome.published:
            prepared.candidate.publication_error = outcome.detail or outcome.reason
        return prepared.candidate

    def _build_resolution_context(
        self, chunk: AnalysisChunk, context
    ) -> ResolutionContext:
        """组装解析上下文：最近说话人（跨 chunk）+ 活跃角色 + 当前场景在场角色。"""
        recent = self._recent_speakers(chunk.book_id, chunk)
        active_rows: list[dict] = []
        for ac in getattr(context, "active_characters", []) or []:
            row = self.repo.get_character(ac.character_id)
            if row is not None and row["book_id"] == chunk.book_id:
                active_rows.append(row)
        state = getattr(context, "narrative_state", None)
        if state is not None:
            for cid in state.active_characters:
                row = self.repo.get_character(cid)
                if (row is not None and row["book_id"] == chunk.book_id
                        and row not in active_rows):
                    active_rows.append(row)

        # 当前场景在场角色（§12）：此前该实参恒为空列表，导致「师兄 / 少年」
        # 这类称呼无法借「谁在场」缩小候选，只能退化成全局 alias 匹配。
        scene_rows: list[dict] = []
        if context.active_scene and context.active_scene.scene_id is not None:
            for entry in self.repo.get_scene_characters(context.active_scene.scene_id):
                if entry.get("character_id") is None:
                    continue
                row = self.repo.get_character(entry["character_id"])
                if row is not None and row["book_id"] == chunk.book_id:
                    scene_rows.append(row)

        return ResolutionContext(
            scene_characters=scene_rows,
            recent_speakers=recent,
            active_characters=active_rows,
        )

    def _recent_speakers(self, book_id: str, chunk: AnalysisChunk) -> list[str]:
        """用正文顺序读取当前块之前最近的已归属对白。"""
        return self.repo.recent_dialogue_speakers(book_id, chunk.global_start)

    def _manual_attributions(self, dialogue_rows: list[dict]) -> list[str]:
        """chunk 范围内人工指定的对白归属，格式 "segment_id → 角色名"。"""
        out: list[str] = []
        for r in dialogue_rows:
            if r.get("speaker_source") != "manual" or r.get("speaker_id") is None:
                continue
            char = self.repo.get_character(r["speaker_id"])
            name = (
                (char.get("canonical_name") or char.get("name"))
                if char
                else "?"
            )
            out.append(f"{_segment_id(r)} → {name}")
        return out

    @staticmethod
    def _chunk_paragraphs(chunk: AnalysisChunk, rows: list[dict]) -> list[dict]:
        """将对白全局坐标投影到归一化的 chunk 正文。跨块对白归属首个片段。"""
        source_spans = chunk.source_spans or [(chunk.global_start, chunk.global_end, 0)]
        source_starts = [start for start, _end, _local in source_spans]
        by_para: dict[int, dict] = {}
        for row in rows:
            index = bisect_right(source_starts, row["global_start"]) - 1
            if index < 0:
                continue
            source_start, source_end, local_start = source_spans[index]
            end = min(row["global_end"], source_end)
            if end <= row["global_start"]:
                continue
            group = by_para.setdefault(
                index,
                {
                    "rel_start": local_start,
                    "rel_end": local_start + source_end - source_start,
                    "segments": [],
                },
            )
            group["segments"].append(
                {
                    "rel_start": local_start + row["global_start"] - source_start,
                    "rel_end": local_start + end - source_start,
                    "text": row["text"],
                    "is_dialogue": True,
                    "segment_id": _segment_id(row),
                }
            )
        return list(by_para.values())

    def _parse_result(
        self,
        chunk: AnalysisChunk,
        raw: dict | None,
        dialogue_list: list[MarkedDialogue],
    ) -> AnalysisResult:
        result = AnalysisResult(chunk_id=chunk.chunk_id)
        if raw is None:
            return result

        text_by_id = {d.segment_id: d.text for d in dialogue_list}
        result.block_summary = raw.get("block_summary", "")
        for s_idx, scene in enumerate(raw.get("scenes", [])):
            # 置信度 = 规则检测器（确定性信号）× 0.4 + LLM 自评 × 0.6。
            # 此前恒为 0.0，等于丢弃了 detector 已经算出的场景置信度。
            rule_conf = scene_detector.location_confidence(
                self._scene_boundaries, chunk.global_start
            )
            llm_conf = float(scene.get("confidence", 0.0) or 0.0)
            result.scenes.append(
                SceneInfo(
                    book_id=chunk.book_id,
                    chapter_index=chunk.chapter_index,
                    scene_index=s_idx,
                    start_offset=chunk.global_start,
                    end_offset=chunk.global_end,
                    location=scene.get("location", ""),
                    time_context=scene.get("time_context", ""),
                    summary=scene.get("summary", ""),
                    confidence=round(
                        max(0.0, min(1.0, 0.4 * rule_conf + 0.6 * llm_conf)), 4
                    ),
                    characters=[str(c) for c in scene.get("characters", []) or []],
                )
            )
        for item in raw.get("dialogues", []):
            result.dialogues.append(
                SpeakerAssignment(
                    segment_id=item["segment_id"],
                    speaker_name=item.get("speaker_name", ""),
                    confidence=item.get("confidence", 0.0),
                    tone=item.get("tone", ""),
                    text=text_by_id.get(item["segment_id"], ""),
                )
            )
        for item in raw.get("new_characters", []):
            result.new_characters.append(
                NewCharacter(
                    name=item["name"],
                    aliases=item.get("aliases", []),
                    role_type=item.get("role_type", "未知"),
                    description=item.get("description", ""),
                )
            )
        result.character_updates = raw.get("character_updates", [])
        result.relationship_updates = raw.get("relationship_updates", [])
        result.events = raw.get("events", [])
        result.facts = raw.get("facts", [])
        return result


def _segment_id(row: dict) -> str:
    return f"ch{row['chapter_index']}:p{row['para_index']}:s{row['span_index']}"


def _segments_to_paragraphs(segments: list[dict]) -> list[ParagraphUnit]:
    """把 segments 行按 (chapter_index, para_index) 还原为段落单位。

    段级分段精确铺满段落（V1 extract_spans 校验保证），
    段落文本 = 各分段文本拼接，全局区间 = 首段起点..末段终点。
    """
    by_para: dict[tuple[int, int], dict] = {}
    for row in segments:
        key = (row["chapter_index"], row["para_index"])
        group = by_para.setdefault(
            key,
            {
                "chapter_index": row["chapter_index"],
                "para_index": row["para_index"],
                "texts": [],
                "min_start": None,
                "max_end": None,
                "is_dialogue": False,
            },
        )
        group["texts"].append(row["text"])
        group["min_start"] = (
            row["global_start"]
            if group["min_start"] is None
            else min(group["min_start"], row["global_start"])
        )
        group["max_end"] = (
            row["global_end"]
            if group["max_end"] is None
            else max(group["max_end"], row["global_end"])
        )
        if row["type"] == "dialogue":
            group["is_dialogue"] = True

    paragraphs: list[ParagraphUnit] = []
    for (ch_idx, para_idx), group in sorted(by_para.items()):
        paragraphs.append(
            ParagraphUnit(
                text="".join(group["texts"]),
                global_start=group["min_start"],
                global_end=group["max_end"],
                chapter_index=ch_idx,
                para_index=para_idx,
                is_dialogue=group["is_dialogue"],
            )
        )
    return paragraphs
