# -*- coding: utf-8 -*-
"""角色排序：旁白/叙述者最顶，其次主角，其余按名字稳定排序。

P5-02 从 Qt 角色面板迁出：排序是纯数据逻辑，Web 端与无 Qt 环境都要能直接用。
"""
from __future__ import annotations

_NARRATOR_NAMES = {"旁白", "叙述者", "_narrator_", "说书人", "说书"}
_NARRATOR_ROLES = {"旁白", "叙述者"}


def sort_characters(characters: list[dict]) -> list[dict]:
    """角色排序：旁白/叙述者最顶，其次主角，其余按名字稳定排序。"""

    def key(char: dict) -> tuple[int, str]:
        name = str(char.get("name") or char.get("canonical_name") or "").strip()
        role = str(char.get("role_type") or "").strip()
        if name in _NARRATOR_NAMES or role in _NARRATOR_ROLES:
            rank = 0
        elif role == "主角":
            rank = 1
        else:
            rank = 2
        return (rank, name)

    return sorted(characters, key=key)
