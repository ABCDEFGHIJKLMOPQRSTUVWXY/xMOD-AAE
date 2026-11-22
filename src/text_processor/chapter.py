from __future__ import annotations

import re


#: 章节标题样式；canonical 解析器复用同一组样式，避免两套「什么算标题」的定义。
HEADING_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"第[一二三四五六七八九十百千万\d]+章\s*[^\n]*"),
    re.compile(r"第[一二三四五六七八九十百千万\d]+卷\s*[^\n]*"),
    re.compile(r"Chapter\s+\d+[^\n]*", re.IGNORECASE),
]


def split(text: str) -> list[tuple[str, str]]:
    # 归一化行尾：QPlainTextEdit 会把 \r\n 折叠为 \n，若保留 \r 则所有
    # 高亮偏移量（按 Python 字符数计算）会与 Qt 文档位置逐行错位。
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    for pattern in HEADING_PATTERNS:
        matches = list(pattern.finditer(text))
        if not matches:
            continue

        chapters: list[tuple[str, str]] = []
        for i, m in enumerate(matches):
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            title = m.group().strip()
            content = text[start:end].strip()
            if content:
                chapters.append((title, content))

        if chapters:
            return chapters

    stripped = text.strip()
    if stripped:
        return [("全文", stripped)]
    return []
