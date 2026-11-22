# -*- coding: utf-8 -*-
"""确定性语料：编码、短对白、重复句、emoji、身份后置揭示与百万字合成样本。

语料只用于测试，不进入产品数据目录；需要写盘时调用方传入路径。
"""
from __future__ import annotations

# 可被 GBK 完整编码的中文正文（不含 emoji / 生僻扩展字符）。
GBK_SAFE = "第一章 归途\n\n风从山口灌下来，带着雪的味道。\n\n“走吧。”老人说。\n"

SHORT_DIALOGUE = (
    "第一章 两个人\n\n"
    "“你来啦。”他说。\n\n"
    "“嗯。”她应了一声，没抬头。\n"
)

REPEATED_SENTENCES = "风吹过窗台。\n" * 40

EMOJI_LINES = (
    "第三章 夜行\n\n"
    "“……别走。”他压低声音，🎉的笑声从街角传来。\n\n"
    "她愣了一下，（竟然）没有回头。\n"
)

# 身份在章节后文才揭示：用于验证「前文匿名指代 → 后文具名」的归属约束。
IDENTITY_REVEAL = (
    "第一章 黑影\n\n"
    "黑影站在门外。\n\n"
    "“谁？”年轻人问。\n\n"
    "黑影没有回答。\n\n"
    "第二章 名字\n\n"
    "“我叫李耀。”黑影终于开口。\n\n"
    "年轻人这才认出他来。\n"
)


def write_file(path: str, text: str, encoding: str = "utf-8") -> str:
    """按指定编码写文本（GBK 场景用于验证编码探测路径）。"""
    with open(path, "w", encoding=encoding, newline="\n") as handle:
        handle.write(text)
    return path


def gbk_bytes(text: str) -> bytes:
    """返回 GBK 字节；含不可编码字符时抛 ``UnicodeEncodeError``。"""
    return text.encode("gbk")


def synthetic_novel(
    total_chars: int = 1_000_000,
    chapter_chars: int = 2000,
    chapter_title: str = "第{n}章 长卷",
) -> str:
    """生成 ``total_chars`` 量级的分章中文正文，内容确定可复现。

    每章由固定模板的标题、旁白与对白组成，章节之间用空行分隔；字符数
    向下取整到整章，便于按章统计与位置断言。
    """
    paragraph = "{}他沿着长堤往前走，风把衣角吹得猎猎作响。“再远一点就到了。”\n\n"
    chapters: list[str] = []
    produced = 0
    index = 1
    while produced < total_chars:
        title = chapter_title.format(n=index) + "\n\n"
        body_parts = [title]
        size = len(title)
        while size < chapter_chars:
            line = paragraph.format(f"第{index}章第{len(body_parts)}段。")
            body_parts.append(line)
            size += len(line)
        chapter = "".join(body_parts)
        chapters.append(chapter)
        produced += len(chapter)
        index += 1
    return "".join(chapters)
