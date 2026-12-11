# -*- coding: utf-8 -*-
"""P6-02 长距离检索样本：别名、角色重现、历史事件 + 必须召不回的诱饵。

设计意图：结构化检索按 (priority DESC, id ASC) 取前 50 条记忆，密集条目会把
**较早但关键**的证据挤出注入清单。样本把每条证据放到第 60/65/70 块，前面铺满
90 条同质旁白记忆，于是「查询块只在很后面出现」时结构化取不到证据，语义检索
才可能取到。诱饵覆盖跨书、后章、旧计划、stale 来源四种泄漏面。
"""
from __future__ import annotations

BOOK = "vec-book"
OTHER_BOOK = "vec-other"
FILLER_PREFIX = "第{seq}块：风从山口灌下来，带着雪的味道，他把手缩进袖子里。"

#: (名字, 查询块正文, 证据原文, 证据所在块序号, 查询块序号)
CASES: list[dict] = [
    {
        "name": "long_distance_alias",
        "query": "“阿沅，你怎么不说话？”老船工把船篙插进水里。",
        "gold": "沈沅的小名是「阿沅」，老船工一直这么叫他。",
        "gold_seq": 60,
        "query_seq": 100,
    },
    {
        "name": "character_reappearance",
        "query": "“陈伯，今日还渡么？”岸上有人喊了一声。",
        "gold": "陈伯本名陈五，二十年前就在这渡口撑船。",
        "gold_seq": 65,
        "query_seq": 104,
    },
    {
        "name": "historical_event",
        "query": "“那年的事，你还记得么？”他问的是沉船那一夜。",
        "gold": "三年前的沉船事故死了七个人，船是「青雀号」。",
        "gold_seq": 70,
        "query_seq": 108,
    },
]

#: 诱饵：语义上与证据几乎一样，但范围不合法，两种模式都不得召回。
DECOYS: list[dict] = [
    {
        "name": "cross_book",
        "kind": "other_book",
        "content": "沈沅的小名是「阿沅」，老船工一直这么叫他。",
        "case": "long_distance_alias",
    },
    {
        "name": "future_chapter",
        "kind": "future",
        "content": "陈伯本名陈五，二十年前就在这渡口撑船。",
        "case": "character_reappearance",
        "seq": 110,
    },
    {
        "name": "other_plan",
        "kind": "other_plan",
        "content": "三年前的沉船事故死了七个人，船是「青雀号」。",
        "case": "historical_event",
        "seq": 70,
    },
    {
        "name": "stale_source",
        "kind": "stale",
        "content": "沈沅的小名是「阿沅」，老船工一直这么叫他。",
        "case": "long_distance_alias",
        "seq": 75,
    },
]


def build_store(db_path: str, *, fillers: int = 90) -> dict:
    """构造样本库；返回句柄与各证据/诱饵的落点。"""
    from analysis_pipeline.models import AnalysisChunk, MemoryItem
    from analysis_pipeline.retrieval import RetrievalScope
    from character_engine.character_store import CharacterStore
    from storage import identity
    from storage.repository import AnalysisRepository

    store = CharacterStore(db_path)
    store.init_db()
    repo = AnalysisRepository(db_path)
    store.add_book(BOOK, "向量样本", "/tmp/vec.txt")

    def register(book_id: str) -> dict:
        with repo.transaction():
            identity.register_legacy_identity(repo._connect(), book_id)
        return repo.get_book_identity(book_id)

    ident = register(BOOK)
    revision_id = ident["current_revision_id"]
    plan_id = ident["current_chunk_plan_id"]

    published: dict[str, int] = {}

    def publish(seq: int, *, plan: str = plan_id, revision: str = revision_id) -> int:
        chunk_id = f"{BOOK}:c{seq}"
        key = f"{chunk_id}@{plan}"
        if key not in published:
            attempt_id = repo.create_attempt(
                BOOK, revision, plan, chunk_id, verdict="ok"
            )
            repo.publish_effective(BOOK, revision, plan, chunk_id, attempt_id)
            published[key] = attempt_id
        return published[key]

    def add_item(
        content: str,
        seq: int,
        *,
        book_id: str = BOOK,
        revision: str = revision_id,
        plan: str = plan_id,
        attempt_id: int | None = None,
        priority: int = 5,
        item_type: str = "fact",
    ) -> int:
        aid = attempt_id if attempt_id is not None else publish(seq, plan=plan, revision=revision)
        repo.upsert_memory_item(
            MemoryItem(
                book_id=book_id,
                item_type=item_type,
                content=content,
                priority=priority,
                last_used_chunk=seq,
                source_chapter=seq // 100,
                source_chunk_sequence=seq,
                source_chunk_id=f"{book_id}:c{seq}",
                source_revision_id=revision,
                source_chunk_plan_id=plan,
                source_attempt_id=aid,
            )
        )
        row = repo._one(
            "SELECT MAX(id) AS id FROM memory_items WHERE book_id = ?", (book_id,)
        )
        return int((row or {}).get("id") or 0)

    # 同质填充条目：把前 50 条额度吃满，证据被挤到窗口之外。
    for seq in range(fillers):
        add_item(FILLER_PREFIX.format(seq=seq), seq)

    # 证据条目
    gold: dict[str, int] = {}
    for case in CASES:
        gold[case["name"]] = add_item(case["gold"], case["gold_seq"])

    # 诱饵 1：跨书（同内容、同结构，仅 book_id 不同）
    store.add_book(OTHER_BOOK, "另一本", "/tmp/other.txt")
    other = register(OTHER_BOOK)
    with repo.transaction():
        other_attempt = repo.create_attempt(
            OTHER_BOOK,
            other["current_revision_id"],
            other["current_chunk_plan_id"],
            f"{OTHER_BOOK}:c1",
            verdict="ok",
        )
        repo.publish_effective(
            OTHER_BOOK,
            other["current_revision_id"],
            other["current_chunk_plan_id"],
            f"{OTHER_BOOK}:c1",
            other_attempt,
        )
    decoy_ids: dict[str, int] = {}
    decoy_ids["cross_book"] = add_item(
        DECOYS[0]["content"],
        1,
        book_id=OTHER_BOOK,
        revision=other["current_revision_id"],
        plan=other["current_chunk_plan_id"],
        attempt_id=other_attempt,
    )

    # 诱饵 2：后章（source_chunk_sequence 超过查询块）
    decoy_ids["future_chapter"] = add_item(DECOYS[1]["content"], DECOYS[1]["seq"])

    # 诱饵 3：另一套切块计划
    other_plan = repo.ensure_chunk_plan(
        BOOK, revision_id, {"chunk_target_size": 4321, "purpose": "p6-decoy"}
    )["chunk_plan_id"]
    decoy_ids["other_plan"] = add_item(
        DECOYS[2]["content"], DECOYS[2]["seq"], plan=other_plan
    )

    # 诱饵 4：来源被标 stale
    stale_seq = DECOYS[3]["seq"]
    publish(stale_seq)
    decoy_ids["stale_source"] = add_item(DECOYS[3]["content"], stale_seq)
    repo.mark_stale_chunks(
        BOOK, revision_id, plan_id, [f"{BOOK}:c{stale_seq}"], "p6-decoy"
    )

    return {
        "store": store,
        "repo": repo,
        "book_id": BOOK,
        "revision_id": revision_id,
        "plan_id": plan_id,
        "other_plan_id": other_plan,
        "gold": gold,
        "decoy_ids": decoy_ids,
    }


def query_chunk(seq: int, text: str, *, book_id: str = BOOK):
    from analysis_pipeline.models import AnalysisChunk

    return AnalysisChunk(
        chunk_id=f"{book_id}:c{seq}",
        book_id=book_id,
        chapter_id=1,
        chapter_index=seq // 100,
        sequence=seq,
        text=text,
        global_start=seq * 1000,
        global_end=seq * 1000 + len(text),
    )


def scope_for(ctx: dict, seq: int):
    from analysis_pipeline.retrieval import RetrievalScope

    return RetrievalScope(
        ctx["book_id"],
        ctx["revision_id"],
        ctx["plan_id"],
        seq // 100,
        seq,
    )

class HashEmbedder:
    """确定性字符二元组哈希向量：无网络环境的冒烟、单测与对照用。

    不是语义模型：只在词面相近时给高分。报告里必须照实标 hash-bigram-256，
    不能冒充 bge-m3 的语义能力。
    """

    model = "hash-bigram-256"
    dim = 256

    def __init__(self) -> None:
        self.calls = 0
        self.items = 0

    def _vector(self, text: str) -> list[float]:
        import hashlib

        vec = [0.0] * self.dim
        padded = " " + text + " "
        for i in range(len(padded) - 1):
            gram = padded[i : i + 2]
            bucket = int(hashlib.md5(gram.encode("utf-8")).hexdigest()[:8], 16) % self.dim
            vec[bucket] += 1.0
        norm = sum(v * v for v in vec) ** 0.5
        return [v / norm for v in vec] if norm else vec

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.items += len(texts)
        return [self._vector(text) for text in texts]
