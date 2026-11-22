# -*- coding: utf-8 -*-
"""规则场景边界检测（参考文档 §7、§12）。

只输出候选边界与置信度，不阻断切分：
- 高置信度（默认 ≥ 0.6）边界可作为 chunk_builder 的切分点；
- 低置信度标记仅记录（可供后续场景表使用），不参与切分。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 时间标记（句中出现即可能开启新场景）
_TIME_PHRASES = (
    "翌日", "次日", "当天", "当夜", "入夜", "清晨", "傍晚", "黄昏", "深夜",
    "黎明", "中午", "午后", "此刻", "此时", "转眼", "这时", "这时节",
)
_TIME_TAIL_RE = re.compile(r"[一二三四五六七八九十百\d]+[日年月]后")

# 地点标记：移动动词 + 地点名词
_PLACE_MOVE_RE = re.compile(
    r"(来到|回到|走进|离开|进了|出了|踏入|奔向|赶往|抵达|赶到|上了|下了)"
)
_PLACE_NOUNS = (
    "大殿", "山门", "洞府", "正堂", "书房", "村口", "客栈", "码头", "山坡",
    "密林", "城墙", "大街", "集市", "河边", "山道", "石阶", "屋内", "屋外",
    "门前", "密室", "庭院", "屋顶", "山巅", "谷底", "湖畔", "桥头", "坟地",
)

# 弱地点标记（置信度低，仅记录）
_WEAK_PLACE_RE = re.compile(r"(窗外|屋里|门外|墙根|路旁|院中|房前|树荫下)")

_DEFAULT_THRESHOLD = 0.6


@dataclass
class SceneBoundary:
    """场景边界：新场景从该段开始。"""

    global_offset: int
    chapter_index: int
    para_index: int
    location: str = ""
    time_context: str = ""
    confidence: float = 0.0


def location_confidence(
    boundaries: list["SceneBoundary"], offset: int, default: float = 0.0
) -> float:
    """取覆盖 ``offset`` 的最后一个场景边界的置信度。

    用于把规则检测器的确定性置信度（§12）回填到落库的 scenes.confidence，
    避免该字段恒为 0.0。无边界覆盖时返回 ``default``。
    """
    value = default
    for boundary in boundaries:
        if boundary.global_offset <= offset:
            value = boundary.confidence
        else:
            break
    return value


def _match_confidence(text: str) -> tuple[float, str, str]:
    """返回 (confidence, location, time_context)。"""
    location = ""
    time_context = ""
    confidence = 0.0

    move = _PLACE_MOVE_RE.search(text)
    place = next((n for n in _PLACE_NOUNS if n in text), None)
    weak_place = _WEAK_PLACE_RE.search(text)
    time_phrase = next((t for t in _TIME_PHRASES if t in text), None)
    time_tail = _TIME_TAIL_RE.search(text)

    if time_phrase:
        time_context = time_phrase
    elif time_tail:
        time_context = time_tail.group()

    if move and place:
        location = place
        confidence = 0.9
    elif time_context and place:
        location = place
        confidence = 0.85
    elif time_context:
        confidence = 0.75
    elif move or place:
        if place:
            location = place
        confidence = 0.65
    elif weak_place:
        location = weak_place.group()
        confidence = 0.5

    return confidence, location, time_context


def detect(
    paragraphs: list,
    threshold: float = _DEFAULT_THRESHOLD,
) -> list[SceneBoundary]:
    """对段落序列做规则场景检测。

    Args:
        paragraphs: 带 text/global_start/chapter_index/para_index 属性的段落。
        threshold: 置信度阈值（>= 阈值才参与切分）。

    Returns:
        有序 SceneBoundary 列表（含全书第 0 段起始边界）。
    """
    boundaries: list[SceneBoundary] = []
    for idx, para in enumerate(paragraphs):
        if idx == 0:
            # 全书起始：必定开启第 0 个场景
            boundaries.append(
                SceneBoundary(
                    global_offset=para.global_start,
                    chapter_index=para.chapter_index,
                    para_index=para.para_index,
                    confidence=1.0,
                )
            )
            continue
        if para.chapter_index != paragraphs[idx - 1].chapter_index:
            # 章节起始：章节内第一段视为新场景起点（置信度 1.0）
            boundaries.append(
                SceneBoundary(
                    global_offset=para.global_start,
                    chapter_index=para.chapter_index,
                    para_index=para.para_index,
                    confidence=1.0,
                )
            )
            continue

        confidence, location, time_context = _match_confidence(para.text)
        if confidence > 0:
            boundaries.append(
                SceneBoundary(
                    global_offset=para.global_start,
                    chapter_index=para.chapter_index,
                    para_index=para.para_index,
                    location=location,
                    time_context=time_context,
                    confidence=confidence,
                )
            )
    return boundaries
