# -*- coding: utf-8 -*-
"""固定测试小说 A（参考文档 §29.2）。

覆盖全部 7 个 case：
  case1 明示说话人 / case2 动作指代 / case3 连续对白 / case4 跨 Chunk /
  case5 Alias 归一 / case6 Scene 切换 / case7 长期沉睡角色。

Ground truth 以 (chapter, para_index, span_index) 为稳定键：
  chapter    章节标题（FixtureChapter.title）
  para_index 正文段落序号（0 起，不含标题行；段落按 \\n\\n 分隔）
  span_index 段落内对白序号（0 起，按 extract_spans 的 is_dialogue 顺序）
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FixtureChapter:
    title: str
    body: str

    @property
    def content(self) -> str:
        """V1 风格章节全文（标题行 + 正文，段间空行分隔）。"""
        return f"{self.title}\n\n{self.body}"

    @property
    def paragraphs(self) -> list[str]:
        return [p for p in (part.strip() for part in self.body.split("\n\n")) if p]


@dataclass(frozen=True)
class GroundTruthDialogue:
    chapter: str
    para_index: int
    span_index: int
    text: str
    speaker: str
    character_id: str
    scene: str
    case: str = ""


@dataclass(frozen=True)
class GroundTruthScene:
    chapter: str
    start_para: int
    end_para: int
    label: str
    location: str = ""
    case: str = ""


@dataclass(frozen=True)
class GroundTruthEntity:
    """角色引用 ground truth（用于 Character Resolution Accuracy）。"""
    chapter: str
    para_index: int
    mention: str
    character_id: str
    case: str = ""


# ── 角色注册表（显示概念 char_xxx，程序内部用整数 id）──────────────
CHARACTERS: dict[str, str] = {
    "char_001": "李耀",
    "char_002": "丁铃铛",
    "char_003": "张三",
    "char_004": "李四",
    "char_005": "铁柱",
    "char_006": "玄真长老",
}

# 永久 Alias 表（代词「他」等不在其中，需上下文解析，不注册为永久 alias）
ALIASES: dict[str, str] = {
    "李耀": "char_001",
    "李师兄": "char_001",
    "师兄": "char_001",
    "少年": "char_001",
    "小相公": "char_001",
    "张三": "char_003",
    "张师兄": "char_003",
    "李四": "char_004",
    "铁柱": "char_005",
    "丁铃铛": "char_002",
    "玄真长老": "char_006",
}


# ── 正文（第一章 ~ 第五章 + 第一百章，中间为确定性填充章）───────────
# 段落之间以空行分隔，与 V1 `\n\s*\n` 段落切分一致。
_CH1 = """夕阳西下，村口的槐树投下长长的影子，晚风里飘着炊烟的气味。

张三远远望见山路尽头的人影，扭头对身边的李四说：“是他回来了。”

张三：“你可算回来了。”

李四：“这些年在外头，吃了不少苦吧？”

张三看着李四，咧嘴笑了笑。

“你来了。”

“嗯，我回来了。”

“最近好吗？”

李耀从山路上走来，一身洗得发白的旧袍子，少年模样，肩上背着一个鼓鼓囊囊的包袱。

张三迎上去，拱手道：“李师兄，师父等你多时了。”

李耀还了一礼：“张师兄辛苦了。”

李四搓着手，笑呵呵地说：“小相公，快进屋喝碗热茶。”

铁柱蹲在墙根下抽着旱烟，半晌才闷声开口：“这事儿怕是没那么简单。”"""

_CH2 = """入夜，李家正堂点起了油灯，昏黄的光映着一桌粗茶淡饭。

张三给李耀斟了碗茶，问道：“路上可还太平？”

“还好，就是听说北边闹了妖物。”

李四接话：“妖物？村北的乱葬岗最近确实不太平，夜里有动静。”

铁柱闷声道：“我在乱葬岗住了几十年，从没见过那种脚印。”

张三皱眉：“那依你之见？”

铁柱敲了敲烟杆：“明日我去看看。”

李耀放下茶碗：“我也去。”"""

_CH3 = """翌日清晨，天玄门大殿之上，白雾缭绕，钟声悠远。

一位白袍老者端坐主位，缓缓开口：“李耀，你可知错？”

李耀躬身：“弟子知错，不该私下山门。”

老者摇头：“你错不在下山，而在鲁莽。”

大殿两侧的弟子们窃窃私语，目光在少年身上打转。

丁铃铛站在人群里，急得直跺脚，忍不住开口：“师父，师兄他……”

老者抬手打断：“不必多言。”"""

_CH4 = """三日后，天玄门山门前，晨雾未散。

丁铃铛拽住李耀的衣袖，眼眶泛红：“你真的要走吗？”

李耀沉默片刻：“我必须去，乱葬岗的事拖不得。”

丁铃铛咬了咬嘴唇，没再说话。"""

_CH5 = """李耀背着包袱，头也不回地踏上山道。

身后传来一声轻叹：“那就算了。”

李耀脚步顿了顿，终究没有回头。"""

_CH100 = """又是一年大雪，李耀重返天玄门。

山门前的石阶上，一个佝偻的身影拄着铁拐，正是铁柱。

铁柱抬头，浑浊的眼睛里闪过光：“老朽等了这么多年，总算把你们等回来了。”

李耀鼻子一酸：“铁柱叔，当年多亏了你。”

铁柱摆摆手：“说这些做什么，进屋吧，酒还温着。”"""

BASE_CHAPTERS: list[FixtureChapter] = [
    FixtureChapter("第一章 归乡", _CH1),
    FixtureChapter("第二章 夜话", _CH2),
    FixtureChapter("第三章 天玄门", _CH3),
    FixtureChapter("第四章 抉择", _CH4),
    FixtureChapter("第五章 启程", _CH5),
]

_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n: int) -> str:
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n - 10] if n > 10 else "")
    tens, ones = divmod(n, 10)
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")


def _filler_chapter(n: int) -> FixtureChapter:
    num = _cn_number(n)
    body = "\n\n".join(
        [
            f"修行无岁月，转眼又是{_cn_number(n % 10 + 1)}个日夜。"
            "李耀在洞府中打坐，灵气顺着经脉缓缓流转。",
            "丁铃铛端着汤药走进来，轻声道：“该歇歇了。”",
            "李耀睁开眼，接过药碗笑道：“多谢。”",
            "窗外山风习习，远处传来几声清越的鸟鸣，一切如常。",
        ]
    )
    return FixtureChapter(f"第{num}章 修行", body)


def compose_full_novel(filler_count: int = 94) -> list[FixtureChapter]:
    """组装完整测试小说：5 个真实章节 + 填充章（6 ~ 99）+ 第一百章。

    填充章内容确定（无随机），供 case7「长期沉睡角色」与
    Memory Retrieval 测试构造长距离间隔使用。
    """
    chapters = list(BASE_CHAPTERS)
    chapters.extend(_filler_chapter(n) for n in range(6, 6 + filler_count))
    chapters.append(FixtureChapter("第一百章 故人", _CH100))
    return chapters


FILLER_COUNT = 94
CHAPTERS: list[FixtureChapter] = compose_full_novel(FILLER_COUNT)
FULL_TEXT: str = "\n\n".join(c.content for c in CHAPTERS)

# ── Ground Truth ───────────────────────────────────────────────────
GROUND_TRUTH: list[GroundTruthDialogue] = [
    # case1 明示说话人 / case2 动作指代 / case3 连续对白 / case5 Alias
    GroundTruthDialogue("第一章 归乡", 1, 0, "是他回来了。", "张三", "char_003", "村口", "case1"),
    GroundTruthDialogue("第一章 归乡", 2, 0, "你可算回来了。", "张三", "char_003", "村口", "case1"),
    GroundTruthDialogue("第一章 归乡", 3, 0, "这些年在外头，吃了不少苦吧？", "李四", "char_004", "村口", "case1"),
    GroundTruthDialogue("第一章 归乡", 5, 0, "你来了。", "张三", "char_003", "村口", "case2"),
    GroundTruthDialogue("第一章 归乡", 6, 0, "嗯，我回来了。", "李四", "char_004", "村口", "case3"),
    GroundTruthDialogue("第一章 归乡", 7, 0, "最近好吗？", "张三", "char_003", "村口", "case3"),
    GroundTruthDialogue("第一章 归乡", 9, 0, "李师兄，师父等你多时了。", "张三", "char_003", "村口", "case5"),
    GroundTruthDialogue("第一章 归乡", 10, 0, "张师兄辛苦了。", "李耀", "char_001", "村口", "case5"),
    GroundTruthDialogue("第一章 归乡", 11, 0, "小相公，快进屋喝碗热茶。", "李四", "char_004", "村口", "case1"),
    GroundTruthDialogue("第一章 归乡", 12, 0, "这事儿怕是没那么简单。", "铁柱", "char_005", "村口", "case7"),
    # 第二章
    GroundTruthDialogue("第二章 夜话", 1, 0, "路上可还太平？", "张三", "char_003", "李家正堂", "case1"),
    GroundTruthDialogue("第二章 夜话", 2, 0, "还好，就是听说北边闹了妖物。", "李耀", "char_001", "李家正堂", "case3"),
    GroundTruthDialogue("第二章 夜话", 3, 0, "妖物？村北的乱葬岗最近确实不太平，夜里有动静。", "李四", "char_004", "李家正堂", "case1"),
    GroundTruthDialogue("第二章 夜话", 4, 0, "我在乱葬岗住了几十年，从没见过那种脚印。", "铁柱", "char_005", "李家正堂", "case7"),
    GroundTruthDialogue("第二章 夜话", 5, 0, "那依你之见？", "张三", "char_003", "李家正堂", "case3"),
    GroundTruthDialogue("第二章 夜话", 6, 0, "明日我去看看。", "铁柱", "char_005", "李家正堂", "case7"),
    GroundTruthDialogue("第二章 夜话", 7, 0, "我也去。", "李耀", "char_001", "李家正堂", "case3"),
    # case6 Scene 切换（李家正堂 → 天玄门大殿）
    GroundTruthDialogue("第三章 天玄门", 1, 0, "李耀，你可知错？", "玄真长老", "char_006", "天玄门大殿", "case1,case6"),
    GroundTruthDialogue("第三章 天玄门", 2, 0, "弟子知错，不该私下山门。", "李耀", "char_001", "天玄门大殿", "case6"),
    GroundTruthDialogue("第三章 天玄门", 3, 0, "你错不在下山，而在鲁莽。", "玄真长老", "char_006", "天玄门大殿", "case6"),
    GroundTruthDialogue("第三章 天玄门", 5, 0, "师父，师兄他……", "丁铃铛", "char_002", "天玄门大殿", "case5,case6"),
    GroundTruthDialogue("第三章 天玄门", 6, 0, "不必多言。", "玄真长老", "char_006", "天玄门大殿", "case6"),
    # case4 跨 Chunk（第四章末尾 ↔ 第五章开头）
    GroundTruthDialogue("第四章 抉择", 1, 0, "你真的要走吗？", "丁铃铛", "char_002", "山门前", "case4"),
    GroundTruthDialogue("第四章 抉择", 2, 0, "我必须去，乱葬岗的事拖不得。", "李耀", "char_001", "山门前", "case4"),
    GroundTruthDialogue("第五章 启程", 1, 0, "那就算了。", "丁铃铛", "char_002", "山道", "case4"),
    # case7 长期沉睡角色回归
    GroundTruthDialogue("第一百章 故人", 2, 0, "老朽等了这么多年，总算把你们等回来了。", "铁柱", "char_005", "天玄门山门", "case7"),
    GroundTruthDialogue("第一百章 故人", 3, 0, "铁柱叔，当年多亏了你。", "李耀", "char_001", "天玄门山门", "case7"),
    GroundTruthDialogue("第一百章 故人", 4, 0, "说这些做什么，进屋吧，酒还温着。", "铁柱", "char_005", "天玄门山门", "case7"),
]

SCENES: list[GroundTruthScene] = [
    GroundTruthScene("第一章 归乡", 0, 12, "村口", "村口槐树下"),
    GroundTruthScene("第二章 夜话", 0, 7, "李家正堂", "李家正堂"),
    GroundTruthScene("第三章 天玄门", 0, 6, "天玄门大殿", "天玄门大殿", "case6"),
    GroundTruthScene("第四章 抉择", 0, 3, "山门前", "天玄门山门前"),
    GroundTruthScene("第五章 启程", 0, 2, "山道", "天玄门山道"),
    GroundTruthScene("第一百章 故人", 0, 4, "天玄门山门", "天玄门山门", "case7"),
]

ENTITIES: list[GroundTruthEntity] = [
    GroundTruthEntity("第一章 归乡", 1, "他", "char_001", "case2"),
    GroundTruthEntity("第一章 归乡", 8, "少年", "char_001", "case5"),
    GroundTruthEntity("第一章 归乡", 9, "李师兄", "char_001", "case5"),
    GroundTruthEntity("第一章 归乡", 10, "张师兄", "char_003", "case5"),
    GroundTruthEntity("第一章 归乡", 11, "小相公", "char_001", "case5"),
    GroundTruthEntity("第三章 天玄门", 4, "少年", "char_001", "case5"),
    GroundTruthEntity("第三章 天玄门", 5, "师兄", "char_001", "case5"),
]

# ── 按 case 索引的辅助结构 ─────────────────────────────────────────
CASE_DIALOGUES: dict[str, list[GroundTruthDialogue]] = {}
for _gt in GROUND_TRUTH:
    for _case in _gt.case.split(","):
        if _case:
            CASE_DIALOGUES.setdefault(_case, []).append(_gt)

CASE_ENTITIES: dict[str, list[GroundTruthEntity]] = {}
for _e in ENTITIES:
    CASE_ENTITIES.setdefault(_e.case, []).append(_e)

CASE_SCENES: dict[str, list[GroundTruthScene]] = {}
for _s in SCENES:
    for _case in _s.case.split(","):
        if _case:
            CASE_SCENES.setdefault(_case, []).append(_s)
