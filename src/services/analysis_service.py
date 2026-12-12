# -*- coding: utf-8 -*-
"""Application Service 层（UI → Service → Pipeline → Storage，参考文档 §24）。

M4：analyze_book 全量分析入口 —— 解析落库 → 切块 → 逐 chunk 分析
（可中断、可续跑），完成后产出 CharacterProfile 列表供现有
voice_mapper/voice_design 与 UI 复用。
"""
from __future__ import annotations

import json
import re
import sys

from analysis_pipeline import budget as budget_api
from analysis_pipeline import convergence as convergence_policy
from analysis_pipeline import reuse as reuse_policy
from analysis_pipeline.analyzer import (
    ANALYZER_VERSION,
    PROMPT_VERSION,
    ExtractionFlags,
    make_llm_caller,
)
from analysis_pipeline.context_builder import ContextBuilder
from analysis_pipeline.models import NarrativeState
from analysis_pipeline.pipeline import AnalysisPipeline
from analysis_pipeline.retrieval import RetrievalScope
from character_engine.character_store import CharacterStore
from character_engine.llm_analyzer import CharacterProfile
from storage.repository import AnalysisRepository
from text_processor import canonical
from text_processor.chapter import split as split_chapters
from text_processor.dialogue import extract_spans

_PARA_SPLIT_RE = re.compile(r"\n\s*\n")

# §25 局部重分析的范围传播上限（chunk 数）：命中位置过靠前时，避免把整本
# 书的后续全部重跑；200 足以覆盖常规单章/单段修正的影响范围。
_DEFAULT_MAX_PROPAGATE = 200


def plan_reanalysis(
    chunks: list,
    direct_targets: set[str],
    propagation_cap: int | None = None,
) -> tuple[set[str], list[str], bool]:
    """规划一次重分析的范围。

    返回 (要重跑的 chunk, 要标 stale 的 chunk, 是否被上限截断)。

    - 直接命中块一律重跑，不管离得多远（相距远的多个目标不能漏）；
    - 传播从最早命中块起到 propagation_cap 块为止（费用/范围上限）；
    - 截断点之后、又不在直接命中里的块：旧结果保留可读，但标 stale，
      不再作为新分析的检索输入、也不允许按旧指纹复用。
    """
    if not direct_targets:
        return set(), [], False
    earliest = min(
        chunk.sequence for chunk in chunks if chunk.chunk_id in direct_targets
    )
    targets = set(direct_targets)
    if not propagation_cap or propagation_cap <= 0:
        limit = len(chunks)
    else:
        limit = earliest + int(propagation_cap)
    targets.update(
        chunk.chunk_id
        for chunk in chunks
        if earliest <= chunk.sequence < limit
    )
    truncated = limit < len(chunks)
    stale = [
        chunk.chunk_id
        for chunk in chunks
        if chunk.sequence >= limit and chunk.chunk_id not in targets
    ]
    return targets, stale, truncated


def parse_book_text(text: str) -> list[dict]:
    """V1 语义解析：章节 → 段落 → 段级分段（main_window._open_book 等价）。

    先归一化换行（CRLF/CR → LF），保证落库偏移与按 "\\n\\n" 重建的
    chunk 文本在同一坐标下，避免 Windows 文本文件 CRLF 导致的错位。
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    chapters: list[dict] = []
    for title, content in split_chapters(text):
        paragraphs = []
        for raw_p in _PARA_SPLIT_RE.split(content):
            stripped = raw_p.strip()
            if len(stripped) >= 5:
                segs = extract_spans(stripped)
                paragraphs.append(
                    {
                        "text": stripped,
                        "segments": [
                            {
                                "text": s.text,
                                "start": s.start,
                                "end": s.end,
                                "is_dialogue": s.is_dialogue,
                                "speaker": s.speaker,
                            }
                            for s in segs
                        ],
                    }
                )
        chapters.append({"title": title, "content": content, "paragraphs": paragraphs})
    return chapters


class AnalysisService:
    def __init__(
        self,
        store: CharacterStore,
        repo: AnalysisRepository,
        pipeline: AnalysisPipeline,
        context_builder: ContextBuilder,
    ):
        self.store = store
        self.repo = repo
        self.pipeline = pipeline
        self.context_builder = context_builder
        # P6-02：检索模式（structured 默认 / hybrid 需已建索引）与 embedding 模型。
        self.retrieval_mode = "structured"
        self.embedding_model = ""
        # P6-03：抽取开关（默认全开）；用于诊断与报告展示。
        self.extraction = ExtractionFlags()

    @classmethod
    def build(
        cls,
        store: CharacterStore,
        repo: AnalysisRepository,
        settings: dict[str, str] | None = None,
        **pipeline_kwargs,
    ) -> "AnalysisService":
        """便捷工厂：按 settings（V2 配置键）组装 pipeline + context builder。

        显式传入的 pipeline_kwargs（chunk_target_size 等 V2 键）优先于 settings。
        """
        settings = settings or store.get_all_settings()

        def v2_int(key: str, default: int) -> int:
            try:
                return int(settings.get(key, "")) or default
            except (TypeError, ValueError):
                return default

        def v2_float(key: str, default: float) -> float:
            try:
                return float(settings.get(key, "")) or default
            except (TypeError, ValueError):
                return default

        _V2_KEYS = (
            "chunk_target_size", "chunk_min_size", "chunk_max_size",
            "overlap_size", "budget_tokens", "output_reserve_tokens",
            "token_per_char", "active_character_limit", "llm_timeout_sec",
            "confidence_threshold",
        )
        overrides = {
            k: pipeline_kwargs.pop(k) for k in list(pipeline_kwargs) if k in _V2_KEYS
        }
        target = overrides.get("chunk_target_size", v2_int("chunk_target_size", 5000))
        min_size = overrides.get("chunk_min_size", v2_int("chunk_min_size", 3000))
        max_size = overrides.get("chunk_max_size", v2_int("chunk_max_size", 6500))
        overlap = overrides.get("overlap_size", v2_int("overlap_size", 500))
        timeout = overrides.get("llm_timeout_sec", v2_float("llm_timeout_sec", 120.0))
        budget = overrides.get(
            "budget_tokens", v2_int("budget_tokens", budget_api.DEFAULT_REQUEST_BUDGET_TOKENS)
        )
        output_reserve = overrides.get(
            "output_reserve_tokens",
            v2_int(
                "output_reserve_tokens", budget_api.DEFAULT_OUTPUT_RESERVE_TOKENS
            ),
        )
        token_per_char = overrides.get(
            "token_per_char", v2_float("token_per_char", 1.0)
        )
        char_limit = overrides.get(
            "active_character_limit", v2_int("active_character_limit", 20)
        )
        create_threshold = overrides.get(
            "confidence_threshold", v2_float("confidence_threshold", 0.8)
        )

        # P6-03：高级知识抽取的逐项开关（默认全开）。
        extraction = ExtractionFlags.from_settings(settings)
        plan_config = budget_api.plan_config(
            model=str(settings.get("llm_model", "")),
            prompt_version=PROMPT_VERSION,
            analyzer_version=ANALYZER_VERSION,
            chunk_target_size=target,
            chunk_min_size=min_size,
            chunk_max_size=max_size,
            overlap_size=overlap,
            budget_tokens=budget,
            output_reserve_tokens=output_reserve,
            token_per_char=token_per_char,
            active_character_limit=char_limit,
            extraction=extraction.as_dict(),
        )
        pipeline = AnalysisPipeline(
            repo,
            call_llm=make_llm_caller(settings),
            chunk_target_size=target,
            chunk_min_size=min_size,
            chunk_max_size=max_size,
            overlap_size=overlap,
            timeout_sec=timeout,
            create_threshold=create_threshold,
            plan_config=plan_config,
            extraction=extraction,
        )
        builder = ContextBuilder(
            budget_tokens=budget,
            token_per_char=token_per_char,
            overlap_size=overlap,
            active_character_limit=char_limit,
            output_reserve_tokens=output_reserve,
        )
        service = cls(store, repo, pipeline, builder)
        service.active_character_limit = char_limit
        service.memory_wake_window = v2_int("memory_wake_window", 5)
        service.llm_model = str(settings.get("llm_model", ""))
        service.plan_config = plan_config
        service.extraction = extraction
        service.retrieval_mode = str(
            settings.get("retrieval_mode", "structured") or "structured"
        ).strip().lower()
        service.embedding_model = str(settings.get("embedding_model", "") or "")
        return service

    # ── 书籍解析 ───────────────────────────────────────────────────
    def parse_book(self, book_id: str) -> list[dict]:
        """加载书籍文件 → 解析 → 幂等同步到 chapters/segments。"""
        book = self.store.get_book(book_id)
        if not book:
            raise FileNotFoundError(f"书籍不存在: {book_id}")
        from text_processor.encoding import load

        text = load(book["filepath"])
        chapters = parse_book_text(text)
        self.repo.sync_book_structure(book_id, chapters)
        # P2-02：同一份原文同时登记规范修订（新解析语义）并映射旧修订的人工
        # 数据。books.current_* 仍指向 legacy 修订，切换是 P2-03 的显式动作，
        # 否则旧有效结果会在读者侧凭空消失。
        self.repo.sync_canonical_revision(book_id, canonical.parse(text))
        return chapters

    # ── 全量分析 ───────────────────────────────────────────────────
    def analyze_book(
        self,
        book_id: str,
        progress_cb=None,
        cancel_event=None,
        version_id: int | None = None,
        force: bool = False,
        job_context: dict | None = None,
    ) -> tuple[list[CharacterProfile], list]:
        """全量分析：逐 chunk 顺序执行，可中断、断点续跑。

        Args:
            force: True 时无视已有结果强制重跑全部 chunk
            （全量重分析 = 新建版本，参考文档 §26）。

        Returns:
            (profiles, segments_with_speakers)：profiles 供现有
            voice_mapper/voice_design 适配；segments 保持 V1 信号形状
            （UI 侧当前不使用）。
        """
        if progress_cb:
            progress_cb(0, 0, "正在读取正文并准备分析…")
        self.parse_book(book_id)
        # P2-04：把本次切块/预算/模型/提示词登记成一条切块计划；配置变化会得到
        # 新的 chunk_plan_id，旧结果不能按旧计划复用（复用规则在 P2-06）。
        # parse_book 会重建章节/段并登记内容真实的 legacy 修订；导入时登记的那条
        # 是「空结构」身份，不能拿它当发布基线，否则首块发布必然 stale。
        identity = self.repo.get_book_identity(book_id) or {}
        revision_id = identity.get("current_revision_id")
        current_plan_id = identity.get("current_chunk_plan_id")
        if revision_id and getattr(self, "plan_config", None):
            self.repo.ensure_chunk_plan(book_id, revision_id, self.plan_config)
            identity = self.repo.get_book_identity(book_id) or identity
            revision_id = identity.get("current_revision_id")
            current_plan_id = identity.get("current_chunk_plan_id")
        if job_context is not None:
            job_context["revision_id"] = revision_id
            job_context["chunk_plan_id"] = current_plan_id
        chunks = self.pipeline.build_chunks(book_id)
        total = len(chunks)
        if total == 0:
            return [], []

        from analysis_pipeline.version_manager import VersionManager

        version_manager = VersionManager(self.repo, book_id)
        if version_id is None:
            version_id = version_manager.create(model_name=self.llm_model)

        # P2-06：复用与否由完整输入指纹决定，而不是「这块曾经成功过」。
        plan_fingerprint = getattr(self.pipeline, "plan_fingerprint", "")
        manual_revision = self.repo.get_manual_revision(book_id)
        reused_count = 0
        processed_count = 0
        failures: list[str] = []

        from analysis_pipeline.memory_manager import MemoryManager

        memory_manager = MemoryManager(
            self.repo,
            book_id,
            active_character_limit=self.active_character_limit,
            wake_window=self.memory_wake_window,
        )
        semantic = self._semantic_recall(book_id, revision_id, current_plan_id)

        if progress_cb:
            self._report_chunk_progress(progress_cb, 0, total, chunks[0])

        for idx, chunk in enumerate(chunks):
            if cancel_event is not None and cancel_event.is_set():
                break
            next_chunk = chunks[idx + 1] if idx + 1 < total else None
            if not force:
                fingerprint = reuse_policy.expected_fingerprint(
                    chunk,
                    revision_id=revision_id or "",
                    chunk_plan_id=current_plan_id or "",
                    plan_fingerprint=plan_fingerprint,
                    manual_revision=manual_revision,
                )
                if (
                    reuse_policy.reusable_attempt(
                        self.repo,
                        book_id=book_id,
                        revision_id=revision_id or "",
                        chunk_plan_id=current_plan_id or "",
                        chunk_id=chunk.chunk_id,
                        fingerprint=fingerprint,
                    )
                    is not None
                ):
                    reused_count += 1
                    if progress_cb:
                        self._report_chunk_progress(progress_cb, idx + 1, total, next_chunk)
                    continue

            state = self._load_narrative_state_before(book_id, chunk)
            active_scene = self._load_active_scene_by_state(book_id, state)
            active_chars = self._load_active_characters(book_id, state)
            # P2-05：检索必须带范围（书/修订/计划/进度），缺失直接报错，
            # 不退回全库查询。
            memory = memory_manager.retrieve(
                chunk,
                state,
                active_chars,
                RetrievalScope(
                    book_id=book_id,
                    revision_id=revision_id or "",
                    chunk_plan_id=current_plan_id or "",
                    chapter_index=chunk.chapter_index,
                    chunk_sequence=chunk.sequence,
                ),
                semantic=semantic,
            )
            context = self.context_builder.build(
                chunks,
                idx,
                narrative_state=state,
                active_scene=active_scene,
                active_characters=memory.active_characters,
                retrieved_memory=memory.retrieved_memory,
                # 最近对白来自上一 chunk 的叙事状态：此前该实参从未传入，
                # ContextWindow.recent_dialogue 恒为空，连续对白/代词判定
                # 失去直接依据（§14.1 第 6 条「最近对话」）。
                recent_dialogue=state.recent_dialogue,
            )
            result = self.pipeline.run_chunk(
                chunk, context, version_id=version_id, job_context=job_context
            )
            if result.publication_error:
                failures.append(result.publication_error)
            else:
                processed_count += 1
                memory_manager.after_chunk(
                    chunk.sequence,
                    memory.active_ids() + state.active_characters,
                )
            if progress_cb:
                self._report_chunk_progress(progress_cb, idx + 1, total, next_chunk)

        version_manager.finish(version_id)
        profiles = self._build_profiles(book_id)
        self.last_run_summary = {
            "kind": "full",
            "processed": processed_count,
            "reused": reused_count,
            "stale": 0,
            "partial": bool(failures),
            "failed": len(failures),
            "error": failures[0] if failures else "",
        }
        return profiles, []

    @staticmethod
    def _report_chunk_progress(progress_cb, completed, total, next_chunk) -> None:
        message = "正在汇总角色并更新音色…"
        if next_chunk is not None:
            chapter = next_chunk.chapter_index + 1
            message = f"正在分析第 {chapter} 个章节中的文本块（{completed + 1}/{total}）…"
        progress_cb(completed, total, message)

    def _load_active_characters(
        self, book_id: str, state: NarrativeState
    ) -> list:
        from analysis_pipeline.models import ActiveCharacter

        active: list = []
        seen: set[int] = set()
        for cid in state.active_characters:
            if cid in seen:
                continue
            seen.add(cid)
            row = self.repo.get_character(cid)
            if row is None or row["book_id"] != book_id:
                continue
            active.append(
                ActiveCharacter(
                    character_id=cid,
                    name=row.get("canonical_name") or row["name"],
                    role_type=row.get("role_type", "未知"),
                    status=row.get("status", "active"),
                )
            )
        return active

    # ── P6-02：可选向量检索 ──────────────────────────────────────
    def _semantic_recall(self, book_id, revision_id, plan_id):
        """混合检索注入点：默认 structured 直接返回 None；索引缺失或不可用也退回结构化。"""
        if getattr(self, "retrieval_mode", "structured") != "hybrid":
            return None
        if not revision_id or not plan_id:
            return None
        try:
            from analysis_pipeline import vector_index
            from config import get_cache_dir

            model = getattr(self, "embedding_model", "") or vector_index.DEFAULT_MODEL
            path = vector_index.build_index_path(
                get_cache_dir(),
                book_id=book_id,
                revision_id=revision_id,
                chunk_plan_id=plan_id,
                model=model,
            )
            index = vector_index.load_cached(path)
            if index is None:
                print(f"[retrieval] 混合模式缺少索引，退回结构化: {path}", file=sys.stderr)
                return None
            return vector_index.SemanticRecall(
                index=index, embedder=vector_index.OllamaEmbedder(model=model)
            )
        except Exception as exc:  # noqa: BLE001 - 可选增强失败不能影响主流程
            print(f"[retrieval] 混合检索不可用，退回结构化: {exc}", file=sys.stderr)
            return None

    # ── P6-01：收敛判定 ──────────────────────────────────────────
    def _assemble_context(
        self, book_id, chunks, index, memory_manager, revision_id, plan_id, semantic=None
    ):
        """组装第 index 块的 (MemorySnapshot, ContextWindow)。纯读，与主循环同一套取数。"""
        chunk = chunks[index]
        state = self._load_narrative_state_before(book_id, chunk)
        active_scene = self._load_active_scene_by_state(book_id, state)
        active_chars = self._load_active_characters(book_id, state)
        memory = memory_manager.retrieve(
            chunk,
            state,
            active_chars,
            RetrievalScope(
                book_id=book_id,
                revision_id=revision_id or "",
                chunk_plan_id=plan_id or "",
                chapter_index=chunk.chapter_index,
                chunk_sequence=chunk.sequence,
            ),
            semantic=semantic,
        )
        context = self.context_builder.build(
            chunks,
            index,
            narrative_state=state,
            active_scene=active_scene,
            active_characters=memory.active_characters,
            retrieved_memory=memory.retrieved_memory,
            recent_dialogue=state.recent_dialogue,
        )
        return memory, context

    def _chunk_signature(
        self, book_id, chunks, index, memory_manager, revision_id, plan_id, semantic=None
    ) -> str | None:
        """第 index 块的输入指纹；判定链路本身出错时返回 None（退回保守传播）。"""
        try:
            _memory, context = self._assemble_context(
                book_id, chunks, index, memory_manager, revision_id, plan_id, semantic
            )
            return self.pipeline.prompt_signature(chunks[index], context)
        except Exception as exc:  # noqa: BLE001 - 收敛是优化，失败不能影响重分析
            print(f"[reanalyze] 收敛判定跳过: {exc}", file=sys.stderr)
            return None
    # ── M9：局部重新分析 ───────────────────────────────────────────
    def reanalyze_range(
        self,
        book_id: str,
        chapter_index: int | None = None,
        segment_ids: list[str] | None = None,
        progress_cb=None,
        cancel_event=None,
        version_id: int | None = None,
        max_propagate_after: int = _DEFAULT_MAX_PROPAGATE,
        job_context: dict | None = None,
        convergence: bool | None = None,
    ) -> list[str]:
        """局部重新分析（参考文档 §25）：定位受影响 chunk → 重建 context
        （前后文 + 人物 + Scene + Narrative State）→ 重跑 → 更新 KB。

        convergence（P6-01）：None 时读设置 reanalysis_convergence（默认开），
        True/False 强制开关。开启时每块发布后比对下一块的输入指纹，未变就复用
        后面的旧结果并提前收束；判据出异常自动退回保守传播。

        Args:
            chapter_index: 按章节重分析；segment_ids: 按段级分段重分析。
            两者可同时给（取并集）。返回重分析的 chunk_id 列表。
        """
        if progress_cb:
            progress_cb(0, 0, "正在确定重分析范围…")
        chunks = self.pipeline.build_chunks(book_id)
        targets: set[str] = set()
        if segment_ids:
            for seg_id in segment_ids:
                row = self.repo.resolve_segment(book_id, seg_id)
                if row is None:
                    continue
                for chunk in chunks:
                    if (
                        chunk.global_start <= row["global_start"] < chunk.global_end
                    ):
                        targets.add(chunk.chunk_id)
                        break
        if chapter_index is not None:
            for chunk in chunks:
                if chunk.chapter_index == chapter_index:
                    targets.add(chunk.chunk_id)
        if not targets:
            return []

        # 受影响范围传播（§25）：重分析会改变该 chunk 的说话人归属与叙事
        # 状态，而后续 chunk 的对白（尤其连续对白「他 / 嗯 / 怎么了」）以及
        # 跨 chunk 的最近对白都依赖前文。只重跑命中块会让后文停留在旧归属上，
        # 因此把「首个命中块之后」的全部 chunk 纳入范围，按时序顺序重跑。
        direct_targets = set(targets)
        last_direct_sequence = max(
            (chunk.sequence for chunk in chunks if chunk.chunk_id in direct_targets),
            default=-1,
        )
        converge = (
            convergence
            if convergence is not None
            else convergence_policy.enabled(self.store)
        )
        targets, stale_ids, truncated = plan_reanalysis(
            chunks, targets, propagation_cap=max_propagate_after
        )
        identity = self.repo.get_book_identity(book_id) or {}
        revision_id = identity.get("current_revision_id")
        current_plan_id = identity.get("current_chunk_plan_id")
        stale_marked = 0
        if stale_ids and revision_id and current_plan_id:
            stale_marked = self.repo.mark_stale_chunks(
                book_id,
                revision_id,
                current_plan_id,
                stale_ids,
                "propagation_limit",
            )

        from analysis_pipeline.memory_manager import MemoryManager
        from analysis_pipeline.version_manager import VersionManager

        version_manager = VersionManager(self.repo, book_id)
        if version_id is None:
            version_id = version_manager.create(model_name=self.llm_model)

        memory_manager = MemoryManager(
            self.repo,
            book_id,
            active_character_limit=self.active_character_limit,
            wake_window=self.memory_wake_window,
        )
        semantic = self._semantic_recall(book_id, revision_id, current_plan_id)
        reanalyzed: list[str] = []
        failures: list[str] = []
        target_chunks = [
            (idx, chunk) for idx, chunk in enumerate(chunks) if chunk.chunk_id in targets
        ]
        total = len(target_chunks)
        converged = False
        converged_at: int | None = None
        reused_after_convergence = 0
        if progress_cb:
            self._report_chunk_progress(progress_cb, 0, total, target_chunks[0][1])
        for completed, (idx, chunk) in enumerate(target_chunks, start=1):
            if cancel_event is not None and cancel_event.is_set():
                break
            # P1-07：不再「先清结果再计算」。清派生行与写新结果在发布事务里成对完成，
            # 于是模型失败/取消时上一次成功的结果仍然可读。
            next_entry = target_chunks[completed] if completed < total else None
            # 收敛判定（P6-01）：只在「已处理完所有直接命中块」之后才允许停，
            # 且先取**发布前**的下游输入指纹作为基线。
            probe = bool(
                converge
                and next_entry is not None
                and chunk.sequence >= last_direct_sequence
                and not failures
            )
            before_signature = (
                self._chunk_signature(
                    book_id,
                    chunks,
                    next_entry[0],
                    memory_manager,
                    revision_id,
                    current_plan_id,
                    semantic,
                )
                if probe
                else None
            )

            memory, context = self._assemble_context(
                book_id, chunks, idx, memory_manager, revision_id, current_plan_id, semantic
            )
            state = context.narrative_state
            result = self.pipeline.run_chunk(
                chunk, context, version_id=version_id, job_context=job_context
            )
            if result.publication_error:
                failures.append(result.publication_error)
            else:
                memory_manager.after_chunk(
                    chunk.sequence,
                    memory.active_ids() + list(getattr(state, "active_characters", []) or []),
                )
                reanalyzed.append(chunk.chunk_id)
            if progress_cb:
                next_chunk = target_chunks[completed][1] if completed < total else None
                self._report_chunk_progress(progress_cb, completed, total, next_chunk)
            if before_signature is None or result.publication_error:
                continue
            after_signature = self._chunk_signature(
                book_id,
                chunks,
                next_entry[0],
                memory_manager,
                revision_id,
                current_plan_id,
                semantic,
            )
            if after_signature is not None and after_signature == before_signature:
                # 下游输入一字未变：后面的块按旧结果复用，不再花模型调用。
                converged = True
                converged_at = chunk.sequence
                reused_after_convergence = total - completed
                break
        version_manager.finish(version_id)
        if converged and progress_cb:
            # 进度按「计划范围」收口到 100%：余下块被证明无需重跑，不是没做完。
            progress_cb(
                total,
                total,
                f"已确认后续 {reused_after_convergence} 块输入未变，复用既有结果",
            )
        if converged:
            # 收敛证明下游输入没变：本轮为传播上限打上的 stale 标记随之失效。
            if stale_ids and revision_id and current_plan_id:
                self.repo.clear_stale_chunks(
                    book_id, revision_id, current_plan_id, stale_ids
                )
            stale_marked = 0
        # 达到上限且没收敛，就不报「全书完成」：partial + stale 交给任务层。
        self.last_run_summary = {
            "kind": "reanalyze",
            "processed": len(reanalyzed),
            "reused": reused_after_convergence,
            "stale": stale_marked,
            "partial": bool(failures) or (bool(truncated) and not converged),
            "failed": len(failures),
            "error": failures[0] if failures else "",
            "truncated": bool(truncated) and not converged,
            "converged": converged,
            "converged_at": converged_at,
        }
        return reanalyzed

    def _propagate_targets(
        self, chunks: list, targets: set[str], max_propagate: int | None = None
    ) -> set[str]:
        """把命中 chunk 之后的所有 chunk 纳入重分析范围（按时序传播）。

        依据：重分析改变 (a) 该 chunk 的段级归属、(b) 叙事状态与最近对白，
        二者都是后续 chunk 上下文的一部分。跨 chunk 连续对白（fixture case4）
        必须整体重跑才能得到与首次全量分析一致的归属。

        Args:
            max_propagate: 传播上限（chunk 数）。命中位置过靠前时避免把整本
                书都重跑一遍；超限则保留命中块 + 紧邻的 ``max_propagate`` 块。
        """
        propagated, _stale, _truncated = plan_reanalysis(
            chunks, targets, propagation_cap=max_propagate
        )
        return propagated

    def _load_narrative_state_before(
        self, book_id: str, chunk
    ) -> NarrativeState:
        """按文本顺序读取目标块前方最近的叙事状态。"""
        from analysis_pipeline.state_manager import StateManager

        prefix = f"{book_id}:c"
        row = self.repo._one(
            """SELECT id, CAST(SUBSTR(chunk_id, ?) AS INTEGER) AS sequence
               FROM narrative_states
               WHERE book_id = ? AND SUBSTR(chunk_id, 1, ?) = ? AND sequence < ?
               ORDER BY sequence DESC, id DESC LIMIT 1""",
            (len(prefix) + 1, book_id, len(prefix), prefix, chunk.sequence),
        )
        if row is None:
            return NarrativeState()
        return StateManager.load_state_at(repo=self.repo, state_id=row["id"])

    def _load_active_scene_by_state(self, book_id: str, state: NarrativeState):
        if not state.current_scene_id:
            return None
        scene_row = self.repo.get_scene(state.current_scene_id)
        if scene_row is None:
            return None
        from analysis_pipeline.models import SceneInfo

        return SceneInfo(
            scene_id=scene_row["id"],
            book_id=book_id,
            chapter_id=scene_row["chapter_id"],
            chapter_index=scene_row.get("chapter_index", 0),
            start_offset=scene_row["start_offset"],
            end_offset=scene_row["end_offset"],
            location=scene_row.get("location", ""),
            time_context=scene_row.get("time_context", ""),
            summary=scene_row.get("summary", ""),
            current_event=scene_row.get("current_event", ""),
            emotional_context=scene_row.get("emotional_context", ""),
            confidence=scene_row.get("confidence", 0.0),
        )

    def get_profiles(self, book_id: str) -> list[CharacterProfile]:
        """公开的角色画像列表（UI 刷新用）。"""
        return self._build_profiles(book_id)

    # ── 输出适配：CharacterProfile（供 voice_mapper/voice_design）──
    def _build_profiles(self, book_id: str) -> list[CharacterProfile]:
        profiles: list[CharacterProfile] = []
        for row in self.repo.list_characters(book_id):
            try:
                personality = json.loads(row.get("personality", "[]") or "[]")
            except json.JSONDecodeError:
                personality = []
            profiles.append(
                CharacterProfile(
                    name=row.get("canonical_name") or row["name"],
                    gender=row.get("gender", "未知"),
                    age_group=row.get("age_group", "未知"),
                    personality=personality,
                    role_type=row.get("role_type", "未知"),
                    speaking_style=row.get("speaking_style", ""),
                    summary=row.get("summary", ""),
                    voice_id=row.get("voice_id", ""),
                )
            )
        return profiles
