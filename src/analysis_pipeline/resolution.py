# -*- coding: utf-8 -*-
"""Character Resolution（参考文档 §11）。

M5 完整版：
- 候选实体提取：连续中文名模式、冒号说话人前缀、说话动词归属、称呼表
- 解析流程（§11.3）：alias/称呼匹配 → 当前 Scene 人物 → 最近 Context 兜底
  → 无法可靠判断则 unresolved（不强行新建角色）
- 代词（他/她/它）：结合最近上下文解析，不注册为永久 alias
- canonical name 选择：最正式全名优先（长名、非称呼、出现频次）
- alias 冲突检测
"""
from __future__ import annotations

import re

from analysis_pipeline.models import NewCharacter
from storage.repository import AnalysisRepository

# 代词/无效名：不创建角色，也不注册 alias
_NON_ENTITY_NAMES = {
    "他", "她", "它", "你", "我", "你们", "我们", "他们", "她们",
    "未知", "不详", "不确定", "unknown", "none", "null", "", "旁白", "解说", "narrator",
}

# 称呼表（alias_type="称呼"；解析不出具体角色时不可作为新建角色依据）
_TITLE_WORDS = {
    "师父", "师傅", "师兄", "师姐", "师弟", "师妹", "师叔", "师伯", "师祖",
    "少年", "少女", "老者", "老丈", "老伯", "前辈", "姑娘", "公子", "少爷",
    "小相公", "老爷", "夫人", "小姐", "大人", "大王", "教主", "掌门",
    "兄弟", "大姐", "大哥", "小弟", "贤弟", "兄长",
}

# 称呼后缀（名字 + 后缀 → 称呼型称呼，如 李师兄 / 铁柱叔）
_TITLE_SUFFIXES = (
    "师父", "师傅", "师兄", "师姐", "师弟", "师妹", "师叔", "师伯",
    "叔", "伯", "婶", "嫂", "兄", "姐", "弟", "妹", "爷", "娘",
    "前辈", "公子", "姑娘", "大人", "夫人", "小姐", "大王", "掌门",
)

_COLON_SPEAKER_RE = re.compile(r"([\u4e00-\u9fff]{1,6})[：:]")
_VERB_SPEAKER_RE = re.compile(
    r"([\u4e00-\u9fff]{2,4}?)(说道|问道|答道|笑道|喊道|叫道|回应道|回答说|说|道|问|喊|叫)"
)
_TRAILING_VERB_RE = re.compile(
    r"(说道|问道|答道|笑道|喊道|叫道|回应道|回答说|说|道|问|喊|叫)$"
)
_NAME_RE = re.compile(r"[\u4e00-\u9fff]{2,4}")

# 默认：低于该置信度的结果不新建角色（文档 §15）
_DEFAULT_CREATE_THRESHOLD = 0.8


def is_full_name(name: str) -> bool:
    """是否像正式人名（2-4 个汉字，非称呼、非代词）。"""
    if name in _NON_ENTITY_NAMES or name in _TITLE_WORDS:
        return False
    if not _NAME_RE.fullmatch(name):
        return False
    return not any(name.endswith(s) for s in _TITLE_SUFFIXES)


def is_title(name: str) -> bool:
    return name in _TITLE_WORDS or any(name.endswith(s) for s in _TITLE_SUFFIXES)


def extract_candidates(text: str) -> list[dict]:
    """从文本提取角色候选实体。

    Returns:
        [{"name", "alias_type", "confidence", "source"}]，按置信度降序去重。
    """
    candidates: dict[str, dict] = {}

    def add(name: str, alias_type: str, confidence: float, source: str):
        if name in _NON_ENTITY_NAMES or len(name) > 6:
            return
        existing = candidates.get(name)
        if existing is None or confidence > existing["confidence"]:
            candidates[name] = {
                "name": name,
                "alias_type": alias_type,
                "confidence": confidence,
                "source": source,
            }

    # 冒号说话人前缀：张三说："…" → 张三（最可靠，去掉尾部说话动词）
    for m in _COLON_SPEAKER_RE.finditer(text):
        name = _TRAILING_VERB_RE.sub("", m.group(1))
        add(name, "name", 0.9, "colon")

    # 说话动词归属：张三说道："…" / 张三说……
    for m in _VERB_SPEAKER_RE.finditer(text):
        name = m.group(1)
        if name in _TITLE_WORDS:
            add(name, "title", 0.7, "verb")
        else:
            add(name, "name", 0.85, "verb")

    # 称呼表（独立出现时仅作称呼候选）
    for word in _TITLE_WORDS:
        if word in text:
            add(word, "title", 0.6, "lexicon")

    return sorted(
        candidates.values(), key=lambda c: c["confidence"], reverse=True
    )


def select_canonical(names: list[str]) -> str:
    """从候选名中选择 canonical：最正式全名优先（长名 → 非称呼 → 频次）。"""
    full = [n for n in names if is_full_name(n)]
    pool = full or [n for n in names if not is_title(n)] or names
    if not pool:
        return ""
    # 长名优先，同长取出现频次（输入顺序近似频次）
    by_len = sorted(dict.fromkeys(pool), key=len, reverse=True)
    return by_len[0]


def find_alias_conflicts(repo: AnalysisRepository, book_id: str) -> list[dict]:
    """同一 alias 归属多个不同角色 → 冲突报告。"""
    rows = repo._rows(
        """SELECT a.alias, COUNT(DISTINCT a.character_id) AS owners,
                  GROUP_CONCAT(c.name) AS names
           FROM character_aliases a
           JOIN characters c ON c.id = a.character_id
           WHERE c.book_id = ?
           GROUP BY a.alias
           HAVING owners > 1""",
        (book_id,),
    )
    return rows


class ResolutionContext:
    """解析上下文：当前 Scene 人物 + 最近 Context（§11.3 顺序）。"""

    def __init__(
        self,
        scene_characters: list[dict] | None = None,
        recent_speakers: list[str] | None = None,
        active_characters: list[dict] | None = None,
    ):
        self.scene_characters = scene_characters or []
        self.recent_speakers = recent_speakers or []
        self.active_characters = active_characters or []

    @classmethod
    def empty(cls) -> "ResolutionContext":
        return cls()


class CharacterResolver:
    def __init__(
        self,
        repo: AnalysisRepository,
        book_id: str,
        create_threshold: float = _DEFAULT_CREATE_THRESHOLD,
    ):
        self.repo = repo
        self.book_id = book_id
        self.create_threshold = create_threshold

    # ── 主入口 ─────────────────────────────────────────────────────
    def resolve(
        self,
        speaker_name: str,
        new_characters: list[NewCharacter] | None = None,
        first_seen: str = "",
        confidence: float = 1.0,
        context: ResolutionContext | None = None,
        first_seen_chapter: int | None = None,
    ) -> tuple[int | None, str]:
        """解析说话人 → (character_id, canonical_name)；无法可靠判断 → (None, "")。

        解析顺序（§11.3）：alias/称呼精确匹配 → 当前 Scene/最近 Context →
        声明的新角色 → 全名且置信度达标才新建；否则 unresolved。
        """
        # 本 chunk 的章节位置：新建角色/别名时记来源（P2-05 按进度检索）。
        self.first_seen_chapter = first_seen_chapter
        name = (speaker_name or "").strip()
        cid, canonical, needs_creation, reason = self.preview(
            name, new_characters, confidence, context
        )
        if cid is not None:
            if reason == "matched":
                canonical = self._promote_canonical(cid, canonical, name)
            return cid, canonical
        if not needs_creation:
            return None, ""

        declared = next((n for n in (new_characters or []) if n.name == name), None)
        cid = self._create_character(
            name, role_type=declared.role_type if declared else "未知", first_seen=first_seen
        )
        if declared:
            for alias in declared.aliases:
                alias = alias.strip()
                if alias.casefold() in _NON_ENTITY_NAMES or alias == name:
                    continue
                self.repo.add_alias(
                    cid,
                    alias,
                    "nickname",
                    0.8,
                    "llm",
                    first_seen_chapter=getattr(self, "first_seen_chapter", None),
                )
        return cid, name

    def preview(
        self,
        speaker_name: str,
        new_characters: list[NewCharacter] | None = None,
        confidence: float = 1.0,
        context: ResolutionContext | None = None,
        preferred_id: int | None = None,
    ) -> tuple[int | None, str, bool, str]:
        """只做匹配，**不建角色、不改 canonical、不写 alias**（P1-03）。

        返回 (character_id, canonical_name, needs_creation, reason)。
        needs_creation=True 表示发布阶段才应该真正创建这个角色。
        """
        name = (speaker_name or "").strip()
        context = context or ResolutionContext.empty()

        if name.casefold() in _NON_ENTITY_NAMES:
            cid, canonical = self._resolve_pronoun(name, context)
            return cid, canonical, False, "pronoun"

        character = self.repo.get_character_by_name(self.book_id, name)
        if character and preferred_id in (None, character["id"]):
            return character["id"], character.get("canonical_name") or character["name"], False, "matched"
        aliases = {
            row["character_id"]: row["canonical_name"]
            for row in self.repo.find_aliases(self.book_id, name)
        }
        if preferred_id is not None:
            if preferred_id in aliases:
                return preferred_id, aliases[preferred_id], False, "matched"
            return None, "", False, "speaker_id_conflict"
        if aliases:
            cid, canonical = self._choose_alias(aliases, context)
            return cid, canonical, False, "matched" if cid is not None else "ambiguous_alias"

        if is_title(name):
            suffix_matches = {
                row["character_id"]: row["canonical_name"]
                for row in self.repo.list_aliases(self.book_id)
                if name in _TITLE_WORDS and row["alias"].endswith(name)
            }
            cid, canonical = self._choose_alias(suffix_matches, context)
            return cid, canonical, False, "title" if cid is not None else "unresolved"

        declared = next(
            (n for n in (new_characters or []) if n.name == name), None
        )
        if declared is not None and confidence >= self.create_threshold:
            return None, name, True, "declared-new"

        if is_full_name(name) and confidence >= self.create_threshold:
            return None, name, True, "full-name-new"

        return None, "", False, "unresolved"

    # ── 各阶段匹配 ─────────────────────────────────────────────────
    @staticmethod
    def _choose_alias(aliases: dict[int, str], context: ResolutionContext) -> tuple[int | None, str]:
        """冲突称呼按场景、最近对白和活跃角色消歧，证据相同则保留未知。"""
        if not aliases:
            return None, ""
        scene_ids = {c.get("id") for c in context.scene_characters}
        active_ids = {c.get("id") for c in context.active_characters}
        recent = {name: i for i, name in enumerate(context.recent_speakers, 1)}
        scores = {
            cid: (cid in scene_ids, recent.get(name, 0), cid in active_ids)
            for cid, name in aliases.items()
        }
        best = max(scores.values())
        winners = [cid for cid, score in scores.items() if score == best]
        if len(winners) != 1:
            return None, ""
        cid = winners[0]
        return cid, aliases[cid]

    def _resolve_pronoun(
        self, name: str, context: ResolutionContext | None
    ) -> tuple[int | None, str]:
        """代词：最近说话人兜底（不注册 alias，置信度低于创建阈值）。"""
        if name not in ("他", "她", "它"):
            return None, ""
        if context is None:
            return None, ""
        for recent in reversed(context.recent_speakers):
            char = self.repo.get_character_by_name(self.book_id, recent)
            if char is not None:
                return char["id"], char.get("canonical_name") or char["name"]
        return None, ""

    def _create_character(
        self,
        name: str,
        role_type: str = "未知",
        first_seen: str = "",
    ) -> int:
        return self.repo.get_or_create_character(
            self.book_id,
            name,
            canonical_name=name,
            role_type=role_type,
            first_seen=first_seen,
            first_seen_chapter=getattr(self, "first_seen_chapter", None),
        )

    def _promote_canonical(self, cid: int, current_canonical: str, alias: str) -> str:
        """若新称呼比当前 canonical 更正式（长全名），提升 canonical，返回新值。"""
        if alias == current_canonical:
            return current_canonical
        chosen = select_canonical([current_canonical, alias])
        if chosen and chosen != current_canonical:
            self.repo.update_character(cid, canonical_name=chosen)
            self.repo.add_alias(
                cid,
                current_canonical,
                "nickname",
                0.8,
                "promotion",
                first_seen_chapter=getattr(self, "first_seen_chapter", None),
            )
        return chosen or current_canonical
