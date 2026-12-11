# -*- coding: utf-8 -*-
"""重分析收敛判定（P6-01）。

保守策略把「首个命中块之后」的块按时序全部重跑（直到传播上限）。收敛策略在
每块发布后比较**下游块的模型输入**是否仍然一致：一致就说明后面所有块的输入
没有被这次重分析改变，可以按旧结果复用它们，不再花模型调用。

判据既不是「摘要相似」也不是「对白没变」，而是逐字比对下游块真实拿到的东西：

1. 提示词正文（`build_analysis_prompt`：前/后文、活跃角色、场景、叙事状态、
   最近对白、记忆、人工约束）；
2. 解析上下文（最近说话人、活跃角色行、场景在场角色）；
3. 全书角色/别名的**身份投影**——解析器能匹配到的名字集合。新角色/新别名即使
   没出现在下一块的提示词里，也可能在更后面的块改变归属，因此必须单独覆盖。

三项全同才收敛；任一不同就退回保守传播。判据本身抛异常时同样退回保守传播
（配置 `reanalysis_convergence=off` 可整体关掉）。
"""
from __future__ import annotations

import hashlib
import json

#: 关闭开关用的设置键（settings 表，ENUM_KEYS 白名单内）。
SETTING_KEY = "reanalysis_convergence"
DEFAULT = "on"

_OFF_VALUES = {"off", "0", "false", "no", "disabled"}


def enabled(store) -> bool:
    """读设置判断是否启用收敛；缺省启用，读不到就按启用处理。"""
    if store is None:
        return True
    try:
        raw = store.get_setting(SETTING_KEY, DEFAULT)
    except Exception:  # noqa: BLE001 - 设置读失败不改变默认语义
        return True
    return str(raw or DEFAULT).strip().lower() not in _OFF_VALUES


def identity_projection(repo, book_id: str) -> str:
    """全书角色/别名身份投影的摘要。

    只取解析器真正会用来匹配的字段（名字、正式名、别称、角色类型），
    排除 last_seen / appearance_count / status 这类每块都会被
    `MemoryManager.after_chunk` 刷新的易变列——否则永远不会收敛。
    """
    characters = repo._rows(
        """SELECT id, name, canonical_name, role_type FROM characters
           WHERE book_id = ? ORDER BY id""",
        (book_id,),
    )
    aliases = repo._rows(
        """SELECT a.character_id, a.alias FROM character_aliases a
           JOIN characters c ON c.id = a.character_id
           WHERE c.book_id = ? ORDER BY a.character_id, a.alias""",
        (book_id,),
    )
    payload = {
        "characters": [
            [row.get("id"), row.get("name"), row.get("canonical_name"), row.get("role_type")]
            for row in characters
        ],
        "aliases": [[row.get("character_id"), row.get("alias")] for row in aliases],
    }
    return _sha256(payload)


def signature(payload: dict) -> str:
    """把下游块输入投影成稳定摘要（键排序、UTF-8、不做平台相关的 repr）。"""
    return _sha256(payload)


def _sha256(payload) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
