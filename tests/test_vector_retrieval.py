# -*- coding: utf-8 -*-
"""P6-02：可选向量检索（结构化 vs 混合）的边界与开关。

硬约束：
- 向量只重排已授权候选：跨书/后章/旧计划/stale 来源一条都不能被「相似」召回；
- 混合模式要能把结构化窗口外的证据补进来，且不能因 embedding 失败拖垮主流程；
- 索认可重建、记录模型与维度，换模型必须重建；
- 默认结构化：没有开关、没有索引时行为与改造前完全一致。
"""
from __future__ import annotations

import json
import os

import pytest

from analysis_pipeline import vector_index
from analysis_pipeline.memory_manager import MemoryManager
from analysis_pipeline.models import NarrativeState
from analysis_pipeline.retrieval import RetrievalScope, ScopedRetrieval
from tests.fixtures import vector_cases as vc


class FakeEmbedder:
    """按文本查表给向量：让「证据最相似」成为确定性事实，与模型质量无关。"""

    model = "fake-rule-v1"

    def __init__(self, special: dict[str, list[float]] | None = None):
        self.special = special or {}
        self.calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [list(self.special.get(text, [0.0, 1.0, 0.0])) for text in texts]


class BrokenEmbedder:
    model = "broken"

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        raise vector_index.EmbedderError("模拟 embedding 不可用")


@pytest.fixture
def store_ctx(tmp_path):
    ctx = vc.build_store(str(tmp_path / "vec.db"), fillers=90)
    try:
        yield ctx
    finally:
        ctx["repo"].close()
        ctx["store"].close()


def _rows_for(ctx, seq: int):
    scope = vc.scope_for(ctx, seq)
    return ScopedRetrieval(ctx["repo"]).memory_items(scope, limit=None), scope


def _index_for(ctx, embedder):
    rows, _scope = _rows_for(ctx, 200)
    return vector_index.VectorIndex.build(
        book_id=ctx["book_id"],
        revision_id=ctx["revision_id"],
        chunk_plan_id=ctx["plan_id"],
        rows=rows,
        embedder=embedder,
    )


# ── 范围：向量不得扩大召回面 ─────────────────────────────────────


def test_hybrid_never_recalls_out_of_scope_decoys(store_ctx):
    ctx = store_ctx
    scope = vc.scope_for(ctx, 108)
    embedder = vc.HashEmbedder()
    index = _index_for(ctx, embedder)
    semantic = vector_index.SemanticRecall(index=index, embedder=embedder)
    retrieval = ScopedRetrieval(ctx["repo"])

    hybrid_ids = {
        int(row["id"])
        for row in retrieval.memory_items_hybrid(
            scope, semantic=semantic, query_text=vc.CASES[2]["query"]
        )
    }
    structured_ids = {
        int(row["id"]) for row in retrieval.memory_items(scope, limit=50)
    }
    for name, decoy_id in ctx["decoy_ids"].items():
        assert decoy_id not in hybrid_ids, f"混合模式召回了范围外知识: {name}"
        assert decoy_id not in structured_ids, f"结构化本来就不该召回: {name}"


def test_hybrid_keeps_scope_required():
    with pytest.raises(Exception):
        ScopedRetrieval.__new__(ScopedRetrieval).memory_items(  # type: ignore[call-arg]
            None, limit=5
        )


# ── 收益：窗口外的证据能被补进来 ─────────────────────────────────


def test_hybrid_brings_back_evidence_outside_structured_window(store_ctx):
    ctx = store_ctx
    case = vc.CASES[0]
    scope = vc.scope_for(ctx, case["query_seq"])
    retrieval = ScopedRetrieval(ctx["repo"])
    gold_id = ctx["gold"][case["name"]]

    structured = retrieval.memory_items(scope, limit=50)
    assert gold_id not in {int(row["id"]) for row in structured}, (
        "前置条件：证据必须落在结构化窗口（前 50 条）之外"
    )

    embedder = FakeEmbedder({case["query"]: [1.0, 0.0, 0.0], case["gold"]: [1.0, 0.0, 0.0]})
    index = _index_for(ctx, embedder)
    semantic = vector_index.SemanticRecall(index=index, embedder=embedder)

    hybrid = retrieval.memory_items_hybrid(
        scope, semantic=semantic, query_text=case["query"]
    )
    assert gold_id in {int(row["id"]) for row in hybrid}, "混合模式应补回窗口外证据"

    mm = MemoryManager(ctx["repo"], ctx["book_id"])
    snapshot = mm.retrieve(
        vc.query_chunk(case["query_seq"], case["query"]),
        NarrativeState(),
        [],
        scope,
        semantic=semantic,
    )
    assert any(case["gold"] in line for line in snapshot.retrieved_memory), (
        "证据要真正进入注入清单（而不只是候选集）"
    )


def test_hybrid_output_is_superset_of_structured(store_ctx):
    ctx = store_ctx
    case = vc.CASES[1]
    scope = vc.scope_for(ctx, case["query_seq"])
    retrieval = ScopedRetrieval(ctx["repo"])
    embedder = FakeEmbedder()
    semantic = vector_index.SemanticRecall(index=_index_for(ctx, embedder), embedder=embedder)

    structured_ids = [int(r["id"]) for r in retrieval.memory_items(scope, limit=50)]
    hybrid_ids = {
        int(r["id"])
        for r in retrieval.memory_items_hybrid(
            scope, semantic=semantic, query_text=case["query"]
        )
    }
    missing = [cid for cid in structured_ids if cid not in hybrid_ids]
    assert not missing, "混合模式不能丢掉结构化结果"


# ── 失败与开关 ───────────────────────────────────────────────────


def test_hybrid_falls_back_when_embedder_fails(store_ctx):
    ctx = store_ctx
    case = vc.CASES[0]
    scope = vc.scope_for(ctx, case["query_seq"])
    retrieval = ScopedRetrieval(ctx["repo"])
    semantic = vector_index.SemanticRecall(
        index=_index_for(ctx, FakeEmbedder()), embedder=BrokenEmbedder()
    )
    hybrid = retrieval.memory_items_hybrid(
        scope, semantic=semantic, query_text=case["query"]
    )
    structured = retrieval.memory_items(scope, limit=50)
    assert [int(r["id"]) for r in hybrid] == [int(r["id"]) for r in structured], (
        "embedding 失败必须退回纯结构化结果"
    )


def test_service_defaults_to_structured_and_needs_index(store_ctx, tmp_path, monkeypatch):
    from services.analysis_service import AnalysisService

    ctx = store_ctx
    service = AnalysisService.build(
        ctx["store"], ctx["repo"], {"llm_mode": "ollama"}
    )
    assert service.retrieval_mode == "structured"
    assert (
        service._semantic_recall(ctx["book_id"], ctx["revision_id"], ctx["plan_id"])
        is None
    )

    service.retrieval_mode = "hybrid"
    monkeypatch.setenv("XMOD_AAE_DATA_DIR", str(tmp_path / "app"))
    assert (
        service._semantic_recall(ctx["book_id"], ctx["revision_id"], ctx["plan_id"])
        is None
    ), "没有索引时混合模式必须退回结构化"

    embedder = FakeEmbedder({"x": [1.0, 0.0, 0.0]})
    index = _index_for(ctx, embedder)
    path = vector_index.build_index_path(
        os.path.join(str(tmp_path / "app"), "cache"),
        book_id=ctx["book_id"],
        revision_id=ctx["revision_id"],
        chunk_plan_id=ctx["plan_id"],
        model=embedder.model,
    )
    index.save(path)
    service.embedding_model = embedder.model
    recall = service._semantic_recall(ctx["book_id"], ctx["revision_id"], ctx["plan_id"])
    assert isinstance(recall, vector_index.SemanticRecall)
    assert recall.index.model == embedder.model


# ── 索引：可重建、带模型版本 ─────────────────────────────────────


def test_index_roundtrip_and_rebuild_contract(store_ctx, tmp_path):
    ctx = store_ctx
    embedder = FakeEmbedder()
    index = _index_for(ctx, embedder)
    path = str(tmp_path / "idx.json")
    index.save(path)

    loaded = vector_index.VectorIndex.load(path)
    assert loaded is not None
    assert loaded.matches(
        book_id=ctx["book_id"],
        revision_id=ctx["revision_id"],
        chunk_plan_id=ctx["plan_id"],
        model=embedder.model,
    )
    assert not loaded.matches(
        book_id=ctx["book_id"],
        revision_id=ctx["revision_id"],
        chunk_plan_id=ctx["plan_id"],
        model="another-model",
    ), "换 embedding 模型必须重建索引"
    assert loaded.dim == 3

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["version"] = "vector-index-v0"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    assert vector_index.VectorIndex.load(path) is None, "旧版索引文件按不可用处理"


def test_cosine_rejects_dimension_mismatch():
    assert vector_index.cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert vector_index.cosine([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0
