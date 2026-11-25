# -*- coding: utf-8 -*-
"""角色排序：旁白/叙述者、主角置顶。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from services.character_sort import sort_characters


def _c(name, role):
    return {"name": name, "role_type": role}


def test_narrator_and_protagonist_on_top():
    chars = [
        _c("路人甲", "龙套"),
        _c("张三", "配角"),
        _c("李耀", "主角"),
        _c("叙述者", "未知"),
        _c("丁铃铛", "主角"),
    ]
    out = sort_characters(chars)
    names = [c["name"] for c in out]
    assert names[0] == "叙述者", names
    assert "李耀" in names[1:3] and "丁铃铛" in names[1:3], names
    assert names[-1] == "路人甲", names


def test_narrator_name_variants_and_missing_fields():
    chars = [
        _c("配角", "配角"),
        {"name": "旁白", "role_type": ""},
        _c("阿猫", "未知"),
        {"name": "说书人", "role_type": "龙套"},
        _c("主角甲", "主角"),
        {"name": "", "canonical_name": "叙述者", "role_type": ""},
    ]
    out = sort_characters(chars)
    names = [c.get("name") or c.get("canonical_name") for c in out]
    top = names[:3]
    assert set(top) == {"旁白", "说书人", "叙述者"}, names
    assert names[3] == "主角甲", names


def test_stable_name_order_within_group():
    chars = [_c("乙", "配角"), _c("甲", "配角"), _c("丙", "主角")]
    out = sort_characters(chars)
    names = [c["name"] for c in out]
    # 组内按 Unicode 码点稳定排序：主角(丙) 置顶，配角内 乙(U+4E59) < 甲(U+7532)
    assert names == ["丙", "乙", "甲"], names
