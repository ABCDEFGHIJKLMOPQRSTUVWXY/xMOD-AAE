# -*- coding: utf-8 -*-
"""LLM 请求预算与切块计划指纹（P2-04）。

旧 ContextBuilder 有一条不能留的路径：正文 token 超过 budget_tokens 就把
previous/next/memory/recent_dialogue 全部清空，导致「有预算」时反而丢掉人工
约束与近期对白。这里把预算拆清楚：

    总预算 = 输出预留 + 可用预算
    可用预算 = 正文 + 必要上下文 + 弹性上下文

- 必要上下文：人工约束、活跃角色、近期对白 —— 先分配，超预算直接报错；
- 正文：分析对象，超预算同样报错（不静默截断，否则分析覆盖会悄悄变小）；
- 弹性上下文：前文/后文/记忆 —— 只在剩余额度内按比例裁剪。

切块计划指纹把模型、提示词版本、切块参数、预算参数一起哈希：任一变化都会得到
新的 plan_id，旧结果不能按旧计划复用（复用规则在 P2-06 落地）。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from storage import identity

PLANNER_VERSION = "planner-v1"

#: 默认总请求预算：覆盖 6500 字上限的正文 + 输出预留 + 一段上下文。
DEFAULT_REQUEST_BUDGET_TOKENS = 12000

#: 默认输出预留：留给模型输出的额度，不计入提示词。
DEFAULT_OUTPUT_RESERVE_TOKENS = 1200


class BudgetError(ValueError):
    """必要部分本身就超预算：请求无法在不丢内容的前提下组装。"""


@dataclass(frozen=True)
class BudgetPlan:
    total_tokens: int
    output_reserve_tokens: int
    available_tokens: int
    body_tokens: int
    necessary_tokens: int
    elastic_tokens: int
    previous_tokens: int
    next_tokens: int
    memory_tokens: int
    token_per_char: float

    @property
    def estimated_prompt_tokens(self) -> int:
        return self.body_tokens + self.necessary_tokens + self.elastic_tokens

    def as_dict(self) -> dict:
        return {
            "total_tokens": self.total_tokens,
            "output_reserve_tokens": self.output_reserve_tokens,
            "available_tokens": self.available_tokens,
            "body_tokens": self.body_tokens,
            "necessary_tokens": self.necessary_tokens,
            "elastic_tokens": self.elastic_tokens,
            "previous_tokens": self.previous_tokens,
            "next_tokens": self.next_tokens,
            "memory_tokens": self.memory_tokens,
            "estimated_prompt_tokens": self.estimated_prompt_tokens,
            "token_per_char": self.token_per_char,
            "planner_version": PLANNER_VERSION,
        }

    def chars(self, tokens: int) -> int:
        if self.token_per_char <= 0:
            return tokens
        return max(0, int(tokens / self.token_per_char))


def estimate_tokens(text: str, token_per_char: float = 1.0) -> int:
    """粗略 token 估算：中文 1 字 ≈ 1 token（系数可配）。"""
    if not text:
        return 0
    return max(1, int(round(len(text) * max(token_per_char, 0.0))))


def plan_request(
    *,
    total_tokens: int,
    output_reserve_tokens: int,
    body_tokens: int,
    necessary_tokens: int,
    token_per_char: float = 1.0,
) -> BudgetPlan:
    """按「输出预留 → 必要部分 → 正文 → 弹性上下文」的顺序分配预算。"""
    total = int(total_tokens)
    reserve = max(0, int(output_reserve_tokens))
    if total <= 0:
        raise BudgetError(f"总预算必须为正数: {total}")
    if reserve >= total:
        raise BudgetError(
            f"输出预留 {reserve} 已吃掉全部预算 {total}，没有提示词额度"
        )
    available = total - reserve
    required = int(body_tokens) + int(necessary_tokens)
    if required > available:
        raise BudgetError(
            "请求超出预算：正文 %d + 必要上下文 %d > 可用 %d"
            "（总预算 %d，输出预留 %d）。请缩小切块或提高预算，"
            "不要清空上下文凑数。"
            % (body_tokens, necessary_tokens, available, total, reserve)
        )
    elastic = available - required
    previous = elastic // 2
    next_tokens = elastic // 4
    memory = elastic - previous - next_tokens
    return BudgetPlan(
        total_tokens=total,
        output_reserve_tokens=reserve,
        available_tokens=available,
        body_tokens=int(body_tokens),
        necessary_tokens=int(necessary_tokens),
        elastic_tokens=elastic,
        previous_tokens=previous,
        next_tokens=next_tokens,
        memory_tokens=memory,
        token_per_char=max(float(token_per_char), 0.0),
    )


def assert_request_fits(plan: BudgetPlan | dict, extra_tokens: int) -> None:
    """追加了计划外内容（例如人工归属提示词）后复核预算。"""
    if extra_tokens <= 0:
        return
    if isinstance(plan, dict):
        body = int(plan.get("body_tokens", 0))
        necessary = int(plan.get("necessary_tokens", 0))
        available = int(plan.get("available_tokens", 0))
        total = int(plan.get("total_tokens", 0))
        reserve = int(plan.get("output_reserve_tokens", 0))
    else:
        body = plan.body_tokens
        necessary = plan.necessary_tokens
        available = plan.available_tokens
        total = plan.total_tokens
        reserve = plan.output_reserve_tokens
    if body + necessary + int(extra_tokens) > available:
        raise BudgetError(
            "追加内容后超出预算：正文 %d + 必要 %d + 追加 %d > 可用 %d"
            "（总预算 %d，输出预留 %d）"
            % (body, necessary, extra_tokens, available, total, reserve)
        )


# ── 切块计划指纹 ────────────────────────────────────────────────────


def plan_config(
    *,
    model: str,
    prompt_version: str,
    analyzer_version: str,
    chunk_target_size: int,
    chunk_min_size: int,
    chunk_max_size: int,
    overlap_size: int,
    budget_tokens: int,
    output_reserve_tokens: int,
    token_per_char: float,
    active_character_limit: int,
    extraction: dict | None = None,
) -> dict:
    """构成「计划」的全部输入；任一字段变化都必须得到新计划。

    extraction（P6-03）：**默认全开时不写入配置**，于是既有书籍的计划指纹保持
    不变、不会被无谓地判为新计划；关掉任一项才新增这个维度（提示词随之改变，
    旧结果不能再复用）。
    """
    config = {
        "planner_version": PLANNER_VERSION,
        "model": model,
        "prompt_version": prompt_version,
        "analyzer_version": analyzer_version,
        "chunk_target_size": int(chunk_target_size),
        "chunk_min_size": int(chunk_min_size),
        "chunk_max_size": int(chunk_max_size),
        "overlap_size": int(overlap_size),
        "budget_tokens": int(budget_tokens),
        "output_reserve_tokens": int(output_reserve_tokens),
        "token_per_char": round(float(token_per_char), 6),
        "active_character_limit": int(active_character_limit),
    }
    if extraction is not None and not all(bool(v) for v in extraction.values()):
        config["extraction"] = {
            key: bool(extraction.get(key, True)) for key in sorted(extraction)
        }
    return config


def plan_fingerprint(config: dict) -> str:
    return identity.config_hash(config)


def plan_id_for(book_id: str, revision_id: str, config: dict) -> str:
    return identity.plan_id_for(book_id, revision_id, plan_fingerprint(config))


def digest_config(config: dict) -> tuple[str, str]:
    """(config_hash, config_json)，写 chunk_plans 用。"""
    config_hash = plan_fingerprint(config)
    config_json = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return config_hash, config_json


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
