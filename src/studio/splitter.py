# -*- coding: utf-8 -*-
"""Studio 确定性切句：段落 → 对白/旁白片段 → 句子。

规则（与 ``docs/design/TTS_STUDIO_SOLUTION.md`` §6.1 一致）：
1. 规范化换行，按换行分段（空行跳过）；
2. 段内复用 ``text_processor.dialogue.extract_spans(min_quote_len=1,
   min_span_len=1)`` 分对白/旁白；
3. 片段内按句末标点（。！？!?…；;）切句，连续标点与收尾引号归入同一句；
4. 超过 200 字的句子优先在逗号/顿号/冒号处断开，实在找不到才硬切。

纯函数、不触库、不触网；输出带原文坐标（相对规范化后全文的码点偏移）。
"""
from __future__ import annotations

from typing import Any

from text_processor.dialogue import extract_spans

MAX_TEXT_CHARS = 200_000
MAX_LINE_CHARS = 200

TERMINATORS = frozenset("。！？!?…；;")
CLOSERS = frozenset("”’」』）)》】\"'")
SOFT_BREAKS = frozenset("，,、：:")
#: 只含引号/标点/空白的片段不单独成为一行（引号是切分副产品，不送给 TTS 朗读）。
_QUOTE_CHARS = frozenset("“”‘’「」『』（）()《》〈〉【】\"'")
_DELIMITER_CHARS = _QUOTE_CHARS | frozenset("…—～~·,.，。！？!?；;：:、\t\r\n ")


def _is_only_delimiters(text: str) -> bool:
    return all(ch in _DELIMITER_CHARS for ch in text)


def _split_long(piece_span: tuple[int, int], text: str) -> list[tuple[int, int]]:
    """把 > MAX_LINE_CHARS 的句子切到 <= 200（优先软标点，否则硬切）。"""
    start, end = piece_span
    result: list[tuple[int, int]] = []
    cursor = start
    while end - cursor > MAX_LINE_CHARS:
        limit = cursor + MAX_LINE_CHARS
        cut = -1
        for pos in range(limit, cursor, -1):
            if text[pos - 1] in SOFT_BREAKS:
                cut = pos
                break
        if cut <= cursor:
            cut = limit
        result.append((cursor, cut))
        cursor = cut
    if cursor < end:
        result.append((cursor, end))
    return result


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """片段内的句子区间（先按标点粗切，再处理超长句）。"""
    spans: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    start = 0
    while i < n:
        ch = text[i]
        if ch in TERMINATORS:
            j = i + 1
            while j < n and (text[j] in TERMINATORS or text[j] in CLOSERS):
                j += 1
            spans.append((start, j))
            i = j
            start = j
            continue
        if ch == "\n":
            if start < i:
                spans.append((start, i))
            i += 1
            start = i
            continue
        i += 1
    if start < n:
        spans.append((start, n))

    trimmed: list[tuple[int, int]] = []
    for a, b in spans:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            trimmed.append((a, b))

    result: list[tuple[int, int]] = []
    for a, b in trimmed:
        if b - a > MAX_LINE_CHARS:
            result.extend(_split_long((a, b), text))
        else:
            result.append((a, b))
    return result


def split_text(text: str) -> list[dict[str, Any]]:
    """把整段剧本切成行草稿。

    Returns:
        ``[{"kind": "narration"|"dialogue", "text": str, "para": int,
        "start": int, "end": int}]``；``start/end`` 相对规范化后的全文。
    """
    if not isinstance(text, str):
        raise ValueError("文本必须是字符串")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(normalized) > MAX_TEXT_CHARS:
        raise ValueError(f"文本超过 {MAX_TEXT_CHARS} 字符上限")
    if not normalized.strip():
        return []

    drafts: list[dict[str, Any]] = []
    offset = 0
    for para_index, para in enumerate(normalized.split("\n")):
        para_start = offset
        offset += len(para) + 1
        if not para.strip():
            continue
        for seg in extract_spans(para, min_quote_len=1, min_span_len=1):
            kind = "dialogue" if seg.is_dialogue else "narration"
            for a, b in _sentence_spans(seg.text):
                raw_piece = seg.text[a:b]
                start_idx = 0
                end_idx = len(raw_piece)
                while start_idx < end_idx and (
                    raw_piece[start_idx].isspace()
                    or raw_piece[start_idx] in _QUOTE_CHARS
                ):
                    start_idx += 1
                while end_idx > start_idx and (
                    raw_piece[end_idx - 1].isspace()
                    or raw_piece[end_idx - 1] in _QUOTE_CHARS
                ):
                    end_idx -= 1
                piece = raw_piece[start_idx:end_idx]
                if not piece or _is_only_delimiters(piece):
                    continue
                # 修剪后的真实坐标（段内偏移 → 全文偏移）
                local_start = seg.start + a + start_idx
                drafts.append(
                    {
                        "kind": kind,
                        "text": piece,
                        "para": para_index,
                        "start": para_start + local_start,
                        "end": para_start + local_start + len(piece),
                    }
                )
    return drafts


def plan_split(
    drafts: list[dict[str, Any]],
    existing: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """重新切句时的复用计划（纯函数）。

    返回 (顺序计划, 末尾保留的锁定行 id, 待删除行 id)：
    - 与旧行同文本的草稿复用旧行 id（保留角色/参数/锁定/音频）；
    - 新文本没有对应旧行的草稿 ``existing_id=None``；
    - 旧行中未被匹配的：锁定行保留（放在末尾，原顺序），非锁定行删除。
    """
    unused = {str(row["id"]) for row in existing}
    ordered: list[dict[str, Any]] = []
    for draft in drafts:
        match_id: str | None = None
        for row in existing:
            rid = str(row["id"])
            if rid in unused and str(row["text"]) == draft["text"]:
                match_id = rid
                break
        if match_id is not None:
            unused.discard(match_id)
        ordered.append({**draft, "existing_id": match_id})

    leftover_locked: list[str] = []
    delete_ids: list[str] = []
    for row in existing:
        rid = str(row["id"])
        if rid not in unused:
            continue
        if int(row.get("locked") or 0):
            leftover_locked.append(rid)
        else:
            delete_ids.append(rid)
    return ordered, leftover_locked, delete_ids
