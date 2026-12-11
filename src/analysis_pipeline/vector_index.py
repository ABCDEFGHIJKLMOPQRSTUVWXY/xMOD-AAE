# -*- coding: utf-8 -*-
"""可选向量检索（P6-02）。

定位：**只做重排，不做召回边界**。所有候选先由 `ScopedRetrieval` 用书/修订/
切块计划/进度/来源有效性/ stale 过滤选出，向量只在这份已授权候选里排先后。
跨书、后章、旧计划、失效来源的条目根本进不了候选集，因此不可能被「相似」召回。

索引是派生数据：按 (book, revision, plan, 模型, 维度) 落一个 sidecar JSON，
随时可重建；记录 embedding 模型与维度，换模型就重建。

默认不启用（设置 `retrieval_mode=structured`）。混合模式 = 现有结构化结果
（超集保底）+ 语义命中的补充条目；embedding 不可用时自动退回结构化。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Protocol

INDEX_VERSION = "vector-index-v1"

#: 默认本地 embedding 模型（本机已装 bge-m3，1024 维；换模型必须重建索引）。
DEFAULT_MODEL = "bge-m3:latest"

#: 结构化检索一次注入的上限（与 MemoryManager 原有限额一致）。
STRUCTURED_LIMIT = 50
#: 混合模式额外补充的语义条目数（受 max_lines 约束，取小值即可）。
SEMANTIC_LIMIT = 6


class EmbedderError(RuntimeError):
    """embedding 调用失败（超时、协议不符、模型缺失）。"""


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _normalize(vec: Iterable[float]) -> list[float]:
    values = [float(v) for v in vec]
    norm = math.sqrt(sum(v * v for v in values))
    if norm <= 0:
        return values
    return [v / norm for v in values]


def cosine(a: list[float], b: list[float]) -> float:
    """单位向量点积；长度不一致返回 0（不猜、不补零对齐）。"""
    if not a or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class OllamaEmbedder:
    """本地 Ollama /api/embed。同步、有超时、批量提交。"""

    def __init__(
        self,
        model: str = "bge-m3:latest",
        url: str = "http://localhost:11434/api/embed",
        timeout_sec: float = 120.0,
        batch_size: int = 16,
    ):
        self.model = model
        self.url = url
        self.timeout_sec = timeout_sec
        self.batch_size = max(1, int(batch_size))
        self.calls = 0
        self.items = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        import httpx

        out: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            self.calls += 1
            try:
                resp = httpx.post(
                    self.url,
                    json={"model": self.model, "input": batch},
                    timeout=self.timeout_sec,
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:  # noqa: BLE001 - 统一折算成 EmbedderError
                raise EmbedderError(f"embedding 调用失败: {exc}") from exc
            vectors = payload.get("embeddings")
            if not isinstance(vectors, list) or len(vectors) != len(batch):
                raise EmbedderError("embedding 返回条数与请求不一致")
            out.extend(_normalize(vec) for vec in vectors)
            self.items += len(batch)
        return out


@dataclass
class VectorIndex:
    """一本书一个切块计划下、某模型的记忆向量索引（可重建）。"""

    book_id: str
    revision_id: str
    chunk_plan_id: str
    model: str
    dim: int
    vectors: dict[int, list[float]] = field(default_factory=dict)
    built_at: float = field(default_factory=time.time)
    version: str = INDEX_VERSION

    # ── 构建 ───────────────────────────────────────────────────────
    @classmethod
    def build(
        cls,
        *,
        book_id: str,
        revision_id: str,
        chunk_plan_id: str,
        rows: list[dict],
        embedder: Embedder,
    ) -> "VectorIndex":
        items = [(int(row["id"]), str(row.get("content") or "")) for row in rows]
        items = [(item_id, text) for item_id, text in items if text.strip()]
        vectors = embedder.embed([text for _id, text in items]) if items else []
        dim = len(vectors[0]) if vectors else 0
        return cls(
            book_id=book_id,
            revision_id=revision_id,
            chunk_plan_id=chunk_plan_id,
            model=getattr(embedder, "model", ""),
            dim=dim,
            vectors={item_id: vec for (item_id, _text), vec in zip(items, vectors)},
        )

    def matches(self, *, book_id: str, revision_id: str, chunk_plan_id: str, model: str) -> bool:
        return (
            self.book_id == book_id
            and self.revision_id == revision_id
            and self.chunk_plan_id == chunk_plan_id
            and self.model == model
        )

    # ── 持久化（sidecar，非权威数据）───────────────────────────────
    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "book_id": self.book_id,
            "revision_id": self.revision_id,
            "chunk_plan_id": self.chunk_plan_id,
            "model": self.model,
            "dim": self.dim,
            "built_at": self.built_at,
            "vectors": {str(k): v for k, v in self.vectors.items()},
        }

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False)
        os.replace(tmp, path)
        return path

    @classmethod
    def load(cls, path: str) -> "VectorIndex | None":
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if data.get("version") != INDEX_VERSION:
            return None
        return cls(
            book_id=data.get("book_id", ""),
            revision_id=data.get("revision_id", ""),
            chunk_plan_id=data.get("chunk_plan_id", ""),
            model=data.get("model", ""),
            dim=int(data.get("dim") or 0),
            vectors={int(k): v for k, v in (data.get("vectors") or {}).items()},
            built_at=float(data.get("built_at") or 0.0),
        )


@dataclass
class SemanticRecall:
    """把「已授权候选行」按与当前正文的语义相似度重排。

    只重排，不扩召回：候选仍是 ScopedRetrieval 过滤出来的那批行。
    """

    index: VectorIndex
    embedder: Embedder
    failures: int = 0

    def rank(self, rows: list[dict], query_text: str, k: int) -> list[dict]:
        if not rows or not query_text.strip() or not self.index.vectors:
            return []
        try:
            query_vec = self.embedder.embed([query_text])[0]
        except EmbedderError:
            self.failures += 1
            raise
        scored = []
        for row in rows:
            vec = self.index.vectors.get(int(row["id"]))
            if vec is None:
                continue
            scored.append((cosine(query_vec, vec), row))
        scored.sort(key=lambda pair: (-pair[0], int(pair[1]["id"])))
        return [row for _score, row in scored[: max(0, int(k))]]


def _safe_part(text: str) -> str:
    """文件名安全化：修订/计划 id 里带冒号（legacy:... / plan:...），Windows 不容许。"""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(text))


def build_index_path(
    cache_dir: str, *, book_id: str, revision_id: str, chunk_plan_id: str, model: str
) -> str:
    name = "__".join(
        [
            _safe_part(book_id),
            _safe_part(revision_id),
            _safe_part(chunk_plan_id),
            _safe_part(model),
        ]
    )
    return os.path.join(cache_dir, "vector", name + ".json")


_lock = threading.Lock()
_cache: dict[str, tuple[float, int, VectorIndex]] = {}


def load_cached(path: str) -> VectorIndex | None:
    """按 (路径, mtime, 大小) 缓存：索引重建后自动换新，不返回上一次的旧索引。"""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (stat.st_mtime, stat.st_size)
    with _lock:
        cached = _cache.get(path)
        if cached is not None and cached[0] == key[0] and cached[1] == key[1]:
            return cached[2]
    index = VectorIndex.load(path)
    if index is not None:
        with _lock:
            _cache[path] = (key[0], key[1], index)
    return index


def clear_index_cache() -> None:
    with _lock:
        _cache.clear()
