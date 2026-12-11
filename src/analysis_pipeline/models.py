# -*- coding: utf-8 -*-
"""V2 分析流水线数据模型（参考文档 §9、§11、§12、§13、§18）。

## 坐标系统（全局约定）
- 全书文本：各章 content（标题行 + 正文）按 "\\n\\n" 连接，形成单一线性文本。
- ``global_start`` / ``global_end``：一律相对全书文本。
  - AnalysisChunk：正文（不含 overlap）区间。
  - 段级 segment（chapters/segments 表）：extract_spans 产出的
    paragraph 级分段区间。
- 段内偏移（segments.start_offset/end_offset）：相对所在段落。
- chunk.text 内的行内 offset：相对 chunk 自身，仅用于展示/调试。

segment_id 为程序生成的稳定标识，格式：
    "ch{chapter_index}:p{para_index}:s{span_index}"
（chapter_index/para_index 以书籍重新解析后的结构为准，跨重解析稳定。）
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AnalysisChunk:
    """一次 LLM 分析的处理单位：真正产生分析结果的正文区间。

    text 为不重叠的正文（overlap 文本由 ContextWindow 的
    previous_text/next_text 承载，不计入本段统计）。
    """

    chunk_id: str
    book_id: str
    chapter_id: int
    chapter_index: int
    sequence: int
    text: str
    global_start: int
    global_end: int
    scene_ids: list[int] = field(default_factory=list)
    # 正文每个段落片段的 (全局起点, 全局终点, 块内起点)。段间空白已归一化。
    source_spans: list[tuple[int, int, int]] = field(default_factory=list)


@dataclass
class SceneInfo:
    """场景实体（参考文档 §12）。"""

    scene_id: int | None = None
    book_id: str = ""
    chapter_id: int | None = None
    chapter_index: int = 0
    scene_index: int = 0
    start_offset: int = 0
    end_offset: int = 0
    location: str = ""
    time_context: str = ""
    summary: str = ""
    current_event: str = ""
    emotional_context: str = ""
    confidence: float = 0.0
    #: 场景在场角色（LLM 给出的称呼，可能尚未解析为 character_id）。
    characters: list[str] = field(default_factory=list)


@dataclass
class NarrativeState:
    """跨 Chunk 持续更新的叙事状态（参考文档 §13）。"""

    current_chapter: int = 0
    current_scene_id: int | None = None
    active_characters: list[int] = field(default_factory=list)
    relationship_updates: list[str] = field(default_factory=list)
    major_events: list[str] = field(default_factory=list)
    recent_summary: str = ""
    recent_dialogue: list[str] = field(default_factory=list)
    important_facts: list[str] = field(default_factory=list)


@dataclass
class ActiveCharacter:
    """活跃角色引用（注入 Context 的角色候选）。"""

    character_id: int
    name: str
    role_type: str = "未知"
    status: str = "active"

    @property
    def prompt_id(self) -> str:
        return f"char_{self.character_id}"

    @property
    def prompt_label(self) -> str:
        return f"{self.prompt_id}={self.name}({self.role_type})"


@dataclass
class ContextWindow:
    """LLM 的推理环境（Chunk + Context 分离，参考文档 §9、§17.3）。

    只有 current_text 的正文产生正式分析结果；
    previous/next/retrieved_memory 仅作上下文，不重复计统计。
    """

    chunk: AnalysisChunk
    previous_text: str = ""
    next_text: str = ""
    active_characters: list[ActiveCharacter] = field(default_factory=list)
    active_scene: SceneInfo | None = None
    narrative_state: NarrativeState = field(default_factory=NarrativeState)
    recent_dialogue: list[str] = field(default_factory=list)
    retrieved_memory: list[str] = field(default_factory=list)
    manual_attributions: list[str] = field(default_factory=list)
    #: 预算分配明细（P2-04）：total/必要/正文/弹性/估算 token。None 表示未规划。
    budget: dict | None = None


@dataclass
class SpeakerAssignment:
    """单个对白分段的说话人归属结果（参考文档 §14、§18）。

    speaker_id 为程序内部整数 character id（LLM 输出中的 char_xxx
    为展示概念，经 resolution 层映射）；无法可靠判断时为 None。
    """

    segment_id: str
    speaker_name: str = ""
    speaker_id: int | None = None
    confidence: float = 0.0
    tone: str = ""
    text: str = ""


@dataclass
class NewCharacter:
    """LLM 声明的新角色（须经 resolution/validator 确认才能建库）。"""

    name: str
    aliases: list[str] = field(default_factory=list)
    role_type: str = "未知"
    description: str = ""


@dataclass
class AnalysisResult:
    """单个 Chunk 的结构化分析结果（参考文档 §18）。

    character_updates / relationship_updates 为宽松 dict 列表
    （字段随提示词演进），其余字段强类型。
    """

    chunk_id: str
    block_summary: str = ""
    scenes: list[SceneInfo] = field(default_factory=list)
    dialogues: list[SpeakerAssignment] = field(default_factory=list)
    new_characters: list[NewCharacter] = field(default_factory=list)
    character_updates: list[dict] = field(default_factory=list)
    relationship_updates: list[dict] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    publication_error: str = field(default="", init=False, repr=False)


@dataclass
class MemoryItem:
    """记忆条目（Active/Cold 分层，参考文档 §17）。"""

    item_id: int | None = None
    book_id: str = ""
    item_type: str = "fact"  # fact | event | character | relationship
    entity_id: str = ""
    content: str = ""
    priority: int = 0
    last_used_chunk: int = 0
    status: str = "active"  # active | cold
    #: 来源（P2-05）：位置用于按进度截断，revision/plan/attempt 用于判定「来源
    #: 是否仍是有效结果」。缺任意一项的旧知识默认不进新分析的检索上下文。
    source_chapter: int | None = None
    source_chunk_sequence: int | None = None
    source_chunk_id: str = ""
    source_revision_id: str = ""
    source_chunk_plan_id: str = ""
    source_attempt_id: int | None = None
