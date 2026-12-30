# xMOD-AAE 模块参考

> **P5-06 已退役桌面端**：`src/main.py`、`src/player/`、`src/ui/`、`src/server/run.py`、`src/server/bootstrap.py`、`src/services/reading_adapter.py` 已删除；本文相关章节保留为历史存档，当前实现以 Web 服务端与 `src/xmod_aae/` 入口为准。

本文按当前源码逐模块描述**真实存在**的公开类/函数与关键行为。凡是只在名称上见到、无法从代码确证的行为，一律标注「未确认」，不做推测。文档口径：签名与行为抄自源码，不引用已删除的模块（`character_engine/aggregator.py`、`speaker_normalizer.py` 已不存在）。

## 1. 分层结构

| 层 | 目录 | 模块 | 一句话职责 |
|---|---|---|---|
| 入口/基础设施 | `src/` | `config.py` `secret_store.py` `xmod_aae/` | 数据目录与 V2 参数默认值；API 密钥的安全读写；CLI/发布清单/诊断 |
| 文本处理 | `src/text_processor/` | `encoding.py` `chapter.py` `dialogue.py` | 二进制→文本（编码探测）、文本→章节、段落→对白/旁白分段 |
| 应用服务 | `src/services/` | `analysis_service.py` | 编排「解析落库 → 切块 → 逐 chunk 分析 → 局部重分析」，向 UI/Web 暴露 `parse_book_text` 与 `AnalysisService` |
| 分析流水线 | `src/analysis_pipeline/` | `models.py` `chunk_builder.py` `scene_detector.py` `context_builder.py` `analyzer.py` `resolution.py` `validator.py` `state_manager.py` `memory_manager.py` `version_manager.py` `pipeline.py` | V2 核心：切块、上下文、LLM 分析、角色解析、校验、叙事状态、记忆、版本 |
| 存储 | `src/storage/` | `repository.py` `migrations.py` | V2 表的全部读写；`PRAGMA user_version` 版本化幂等迁移 |
| 角色引擎 | `src/character_engine/` | `character_store.py` `llm_analyzer.py` `voice_mapper.py` `voice_design.py` | V1 表读写（books/characters/voice_map/settings）；LLM 底层调用；角色→音色分配；自然语言音色描述 |
| 语音合成 | `src/tts_engine/` | `segment_builder.py` `cache_manager.py` `preloader.py` `voice_registry.py` `edge_tts_client.py` `audio_converter.py` `drivers/` | 分段合成单元构建、缓存键与淘汰、共享预载循环、音色表、两个引擎驱动 |
| 播放（桌面端，已删除） | `src/player/` | — | P5-06 退役；播放决策在 `server/playback.py`，出声在浏览器 |
| 界面（桌面端，已删除） | `src/ui/` | — | P5-06 退役；界面在 `web/` |
| 服务端（Web） | `src/server/` | `app.py` `deps.py` `hub.py` `auth.py` `config.py` `contracts/` `reader_service.py` `playback.py` `analysis_jobs.py` `preloader.py` `endpoints/` | FastAPI 应用、SSE hub、无头播放会话、章节视图契约、8 组端点 |
| 前端（Web） | `web/src/` | `api/` `audio/` `reader/` `stores/` `components/` `views/` | Vue3 + Pinia 客户端：HTTP/SSE 接入、HTMLAudio 引擎、渲染模型与组件 |

```mermaid
flowchart TB
    subgraph FE["前端"]
        UI["src/ui（PyQt6 桌面端）"]
        WEB["web/src（Vue3 + Pinia）"]
    end

    subgraph SRV["服务端 src/server"]
        APP["app.py + endpoints（8 组路由）"]
        HUB["hub.py（SSE）"]
        RDS["reader_service.py（章节视图契约）"]
        PLAY["playback.py（无头播放会话）"]
        JOBS["analysis_jobs.py（后台分析）"]
        DEPS["deps.py（进程级单例）"]
    end

    subgraph CORE["共享核心"]
        SVC["services/analysis_service.py"]
        PIPE["analysis_pipeline/（11 模块）"]
        STO["storage/repository.py + migrations.py"]
        CE["character_engine/"]
        TTS["tts_engine/（含 drivers）"]
        TP["text_processor/"]
    end

    PL["player/（Qt + pygame）"]

    UI --> PL
    UI --> SVC
    UI --> STO
    UI --> CE
    UI --> TTS
    WEB --> APP
    APP --> DEPS
    APP --> RDS
    APP --> PLAY
    APP --> JOBS
    PLAY --> HUB
    JOBS --> HUB
    DEPS --> STO
    DEPS --> CE
    DEPS --> TTS
    DEPS --> SVC
    RDS --> TP
    RDS --> TTS
    PLAY --> TTS
    JOBS --> SVC
    SVC --> PIPE
    SVC --> STO
    PIPE --> STO
    PIPE --> CE
    PIPE --> TP
    TTS --> CE
```

## 2. 入口与基础设施

### `src/main.py` — 桌面端进程入口（历史存档，P5-06 已删除）

- `main()`：设 `QT_QPA_PLATFORM=windows:darkmode=0`、`PYGAME_HIDE_SUPPORT_PROMPT=1` → `pygame.init()` + `pygame.mixer.init()` → `QApplication`（Fusion 风格）→ `MainWindow().show()` → `app.exec()`；`finally` 里 `pygame.mixer.quit()` / `pygame.quit()`。
- 导入语句是 `from ui.main_window import MainWindow`，**不带包前缀**。为什么重要：在仓库根目录执行 `python -m src.main` 会以 `ModuleNotFoundError: No module named 'ui'` 退出，必须先让 `src/` 进入 `sys.path`（`cd src && python main.py`，或 `PYTHONPATH=src python -m src.main`）。桌面端入口没有像 `src/server/run.py` 那样调用 `bootstrap.ensure_paths()`。

### `src/config.py` — 数据目录与 V2 参数默认值

- `get_app_data_dir()` → `%APPDATA%/xMOD-AAE`（无 `APPDATA` 时 `~/xMOD-AAE`），自动 `makedirs`；`get_books_dir()` → 其下 `books/`；`get_cache_dir()` → 其下 `cache/`；`get_db_path()` → 其下 `store.db`。
- `V2_CONFIG_DEFAULTS: dict[str, str]`：`chunk_target_size=5000`、`chunk_min_size=3000`、`chunk_max_size=6500`、`overlap_size=500`、`budget_tokens=2000`、`active_character_limit=20`、`confidence_threshold=0.8`、`token_per_char=1.0`。这些值只作缺省，实际读 `settings` 表。
- `get_v2_config(store) -> dict[str, str]`、`get_v2_int(store, key, default=0) -> int`、`get_v2_float(store, key, default=0.0) -> float`。注意 `get_v2_*` 与 `AnalysisService.build` 内部各有一套同名解析逻辑，后者不调用这里的函数。

### `src/secret_store.py` — 密钥存储

- 常量：`_SERVICE = "xMOD-AAE"`、`_SECRET_KEYS = ("mimo_api_key", "llm_api_key")`、`_SECRET_FILE = "secrets.json"`。
- `is_secret_key(key) -> bool`；`get_secret(key, default="") -> str`；`set_secret(key, value) -> None`；`clear_secret(key) -> None`。
- 规则：**读**先 keyring（`keyring.get_password`），取到非空即返回，否则读 `secrets.json`；**写**先 keyring，成功即 return，异常才落到文件；**清**两边都动。所有异常都被吞掉，密钥存储失败不会中断应用。

## 3. 文本处理 `src/text_processor/`

### `src/text_processor/encoding.py` — 编码探测

- `load(filepath) -> str`：二进制读入 → `chardet.detect()`；置信度 ≥ 0.7 时按探测结果解码，失败则依次尝试 `GBK / GB2312 / GB18030 / UTF-8 / UTF-16`；全失败抛 `UnicodeDecodeError`。

### `src/text_processor/chapter.py` — 章节切分

- `split(text) -> list[tuple[str, str]]`：先把 `\r\n` / `\r` 归一为 `\n`（**为什么**：`QPlainTextEdit` 会把 CRLF 折叠成 LF，若保留 `\r`，所有按 Python 字符数计算的高亮偏移会与 Qt 文档位置逐行错位，这个归一化在桌面端与 Web 端都被依赖）。
- 三组正则按顺序尝试：`第[一二三四五六七八九十百千万\d]+章\s*[^\n]*`、`第…卷…`、`Chapter\s+\d+[^\n]*`（忽略大小写）；**首个能切出内容的模式生效**，后续模式不再尝试。
- 每章 `title = m.group().strip()`，`content = text[start:end].strip()`；无任何章节标记时返回 `[("全文", text.strip())]`，空文本返回 `[]`。

### `src/text_processor/dialogue.py` — 对白/旁白分段

- 数据类 `DialogueSegment(text, speaker=None, start=0, end=0, is_dialogue=False)`，`start/end` 为**段落内相对偏移**。
- `extract_spans(paragraph) -> list[DialogueSegment]`（`extract()` 是它的兼容别名）：
  1. `_find_quotes`：栈式匹配 6 组引号对（`「」`、`『』`、`“”`、`‘’`、全角直引号、半角直引号），同字符闭引号单独处理；引号内长度 ≥3 才算对白。
  2. `_find_colon_spans` + `_find_colon_dialogue_spans`：匹配 `[_COLON_SPEAKER_RE]`（1–6 个汉字/词字符 + `：`/`:`）的说话人前缀，取其**之后**到下一个前缀之前的内容作为对白区间。
  3. `_resolve_overlaps`：把引号与冒号区间排序后合并；引号优先，嵌套引号被外层包含时丢弃，交叉区间被切开；最后过滤掉 `长度 < 2` 的区间（**为什么**：这些区间会被当作对白送进 TTS，过短片段没有合成价值且容易是标点噪声）。
  4. `_merge_segments`：区间之间补旁白段，产出覆盖整段的序列。
  5. `_validate_segments`：逐段 `find` 校验「拼接 == 原文」，不满足则**整体退化为单个旁白段**。为什么：偏移量必须在任何文本下都自洽，宁可放弃分段也不能让高亮/播放错位。

## 4. 应用服务 `src/services/`

### `src/services/analysis_service.py` — 分析编排

模块级函数：

- `parse_book_text(text) -> list[dict]`：**V1/V2 共用的解析口径**。先归一 `\r\n`/`\r` 为 `\n`，再 `chapter.split` 切章，每章按 `re.compile(r"\n\s*\n")` 切段，段落 `strip()` 后长度 ≥5 才保留并跑 `extract_spans`；返回结构为 `[{"title", "content", "paragraphs": [{"text", "segments": [{"text","start","end","is_dialogue","speaker"}]}]}]`。Web 的章节视图与黄金对拍都以上述口径为准。

类 `AnalysisService`：

- `__init__(store, repo, pipeline, context_builder)`；实例属性含 `active_character_limit`、`memory_wake_window`、`llm_model`。
- `build(cls, store, repo, settings=None, **pipeline_kwargs) -> AnalysisService`：从 settings 解析 V2 键（`chunk_target_size / chunk_min_size / chunk_max_size / overlap_size / budget_tokens / token_per_char / active_character_limit / llm_timeout_sec / confidence_threshold`），显式 kwargs 优先；构造 `AnalysisPipeline`（`call_llm=make_llm_caller(settings)`）与 `ContextBuilder`。`memory_wake_window` 缺省 5。
- `parse_book(book_id) -> list[dict]`：读文件 → `parse_book_text` → `repo.sync_book_structure`（幂等重建 chapters/segments 并回填归属）。
- `analyze_book(book_id, progress_cb=None, cancel_event=None, version_id=None, force=False) -> tuple[list[CharacterProfile], list]`：`parse_book` → `pipeline.build_chunks` → `VersionManager.create`（未显式给 version_id 时新建并设为当前版本）→ 逐 chunk：已处理（`repo.get_done_chunks`，`force=True` 时从空集开始）则跳过并计数、否则组装 state/scene/active_characters/memory/context 后 `pipeline.run_chunk`，最后 `version_manager.finish` 并返回 `(profiles, [])`。**第二个返回值恒为空列表**（保留 V1 信号形状，UI 不使用）。
- `reanalyze_range(book_id, chapter_index=None, segment_ids=None, progress_cb=None, cancel_event=None, version_id=None, max_propagate_after=200) -> list[str]`：按 `segment_ids`（经 `repo.resolve_segment` 定位后按 `chunk.global_start <= row["global_start"] < chunk.global_end` 命中 chunk）与/或 `chapter_index` 求并集 → `_propagate_targets` → 逐目标 chunk：清旧结果 → `_load_narrative_state_before` → 重建 context → 重跑 → 返回重跑过的 chunk_id 列表。
- `_propagate_targets(chunks, targets, max_propagate=None) -> set[str]`：找到**最小的命中 sequence**，把 `[earliest, earliest + max_propagate)` 区间内的 chunk 全部纳入目标（按时序向前传播）。为什么：重分析会改变该 chunk 的段级归属与叙事状态，后续 chunk（尤其连续对白「他 / 嗯 / 怎么了」）的归属与「最近对白」都依赖前文，只重跑命中块会让后文停留在旧归属上；上限用来避免命中位置太靠前时把整本书重跑。
- `_load_narrative_state_before(book_id, chunk) -> NarrativeState`：`SELECT ns.id, ns.chunk_id FROM narrative_states ns JOIN analysis_results ar ON ar.book_id = ns.book_id AND ar.chunk_id = ns.chunk_id ORDER BY ns.id`，用 `chunk_id` 形如 `<book_id>:c<sequence>` 的尾部数字取 `sequence** < chunk.sequence` 的最后一条，经 `StateManager.load_state_at` 还原；没有则返回空 `NarrativeState()`。为什么按 sequence 而不是按行 id 顺序：重分析刚清空了目标 chunk 的状态，按 id 找「前一行」会退化成取全库最新状态（即后文状态），上下文会倒流。
- `_clear_chunk_results(book_id, chunk)`：清 `analysis_results` / `processing_history` / `narrative_states`（按 chunk_id），清 `segments` 归属与 `scenes`（按 `global_start..global_end` 区间；`speaker_source='manual'` 的行被 SQL 条件排除）。
- `_load_narrative_state` / `_load_active_scene` / `_load_active_scene_by_state` / `_load_active_characters`：分别从 `narrative_states` 最新行、`scenes` 行、`characters` 行组装 `NarrativeState` / `SceneInfo` / `ActiveCharacter`。
- `get_profiles(book_id) -> list[CharacterProfile]`：从 `repo.list_characters` 反向拼 V1 画像（`personality` 从 JSON 解析，失败退化为 `[]`）；供 voice_mapper 与 UI 复用。

## 5. 分析流水线 `src/analysis_pipeline/`

### `src/analysis_pipeline/models.py` — 数据模型与坐标约定

数据类：`AnalysisChunk(chunk_id, book_id, chapter_id, chapter_index, sequence, text, global_start, global_end, scene_ids=[])`、`SceneInfo(scene_id=None, book_id="", chapter_id=None, chapter_index=0, scene_index=0, start_offset=0, end_offset=0, location="", time_context="", summary="", current_event="", emotional_context="", confidence=0.0)`、`NarrativeState(current_chapter=0, current_scene_id=None, active_characters=[], relationship_updates=[], major_events=[], recent_summary="", recent_dialogue=[], important_facts=[])`、`ActiveCharacter(character_id, name, role_type="未知", status="active")`、`ContextWindow(chunk, previous_text="", next_text="", active_characters=[], active_scene=None, narrative_state=NarrativeState(), recent_dialogue=[], retrieved_memory=[], manual_attributions=[])`、`SpeakerAssignment(segment_id, speaker_name="", speaker_id=None, confidence=0.0, tone="", text="")`、`NewCharacter(name, aliases=[], role_type="未知", description="")`、`AnalysisResult(chunk_id, block_summary="", scenes=[], dialogues=[], new_characters=[], character_updates=[], relationship_updates=[], events=[], facts=[])`、`MemoryItem(item_id=None, book_id="", item_type="fact", entity_id="", content="", priority=0, last_used_chunk=0, status="active")`。

`AnalysisChunk.scene_ids` 存的是**场景序号（`_make_chunk` 里 `scene_order` 的下标）**，不是 `scenes.id`——不要当外键使用。`AnalysisChunk.chapter_id` 在 `chunk_builder` 里被填成 `chapter_index`，随后由 `pipeline.build_chunks` 校正为 `chapters.id`（见下文）。

### `src/analysis_pipeline/chunk_builder.py` — 语义切分

- `ParagraphUnit(text, global_start, global_end, chapter_index, para_index, is_dialogue=False)`、`ChunkBoundary(split_after, priority, reason="")`。默认目标 `5000 / 3000 / 6500`。
- `build_chunks(paragraphs, scene_boundaries=None, *, book_id="", target=5000, min_size=3000, max_size=6500, scene_confidence_threshold=0.6) -> list[AnalysisChunk]`：
  1. 先把超过 `max_size` 的单段按句子边界拆（`_split_oversized_paragraph`，无句读时在 `max_size` 处硬切）；
  2. 收集 `confidence >= scene_confidence_threshold` 的场景边界偏移；
  3. 窗口至少累积到 `target`（撞 `max_size` 即停，`max_size` 是硬上限，`min_size`/`target` 是软目标）；
  4. `_best_boundary` 在窗口内选最优切点，优先级：章节边界 4 > 场景边界 3 > 对白↔旁白转换 2 > 段落 1；同优先级时强边界（≥3）取**最早**（保持章节/场景原子性），弱边界取最右（贴近 target）；
  5. `_extend_for_min_size` 把低于 `min_size` 的块沿段落边界向后吃进后续段落，但**不越过章节边界、高置信度场景边界与 `max_size`**；
  6. `_make_chunk` 生成 `chunk_id = f"{book_id}:c{sequence}"`。
- **长度口径**：窗口累积与 `_chunk_len` 都用「段落文本长度 + 段间 `"\n\n"` 分隔符」（`2 * (end - start)`），与 `_make_chunk` 的 `"\n\n".join(...)` 一致；不这样算会低估实际送进 LLM 的正文长度。
- `previous_context_text(chunks, index, overlap_size) -> str` / `next_context_text(...) -> str`：返回相邻 chunk 正文的尾部/头部片段，**只作上下文**，其区间属于相邻 chunk 的 `global_start/global_end`，不会再次计入本 chunk 的正文统计（正文区间互不重叠）。

### `src/analysis_pipeline/scene_detector.py` — 规则场景边界

纯正则，无 LLM、无向量：

- `SceneBoundary(global_offset, chapter_index, para_index, location="", time_context="", confidence=0.0)`。
- `detect(paragraphs, threshold=0.6) -> list[SceneBoundary]`：第 0 段与每章第一段直接给 `confidence=1.0` 的边界；其余段落由 `_match_confidence` 打分——移动动词 + 地点名词 0.9、时间词 + 地点 0.85、仅时间词 0.75、仅移动动词或地点 0.65、弱地点词 0.5。
- `location_confidence(boundaries, offset, default=0.0) -> float`：取覆盖该偏移的最后一个边界置信度，供 `pipeline` 把规则置信度融合进 `scenes.confidence`。
- 词表为模块级常量（`_TIME_PHRASES`、`_TIME_TAIL_RE`、`_PLACE_MOVE_RE`、`_PLACE_NOUNS`、`_WEAK_PLACE_RE`），是人工枚举而非学习模型。

### `src/analysis_pipeline/context_builder.py` — 上下文组装与预算裁剪

- `estimate_tokens(text, token_per_char=1.0) -> int`：`max(1, round(len(text) * token_per_char))`。
- `ContextBuilder(budget_tokens=2000, token_per_char=1.0, overlap_size=500, active_character_limit=20)`；`build(chunks, index, narrative_state=None, active_scene=None, active_characters=None, recent_dialogue=None, retrieved_memory=None) -> ContextWindow`。
- previous/next 文本先取 overlap 片段，取得空则回退到相邻 chunk 全文；随后 `_trim` 按优先级裁剪：正文已占满预算 → 全部上下文丢弃；否则依次丢 `retrieved_memory` 末端、裁 `previous_text` 头部（保近端）、裁 `next_text` 尾部（保近端）、丢最旧的 `recent_dialogue`；`active_characters` 按 `active_character_limit` 截断。

### `src/analysis_pipeline/analyzer.py` — LLM 结构化分析

- 常量 `PROMPT_VERSION = "speaker-v1.0"`、`ANALYZER_VERSION = "0.1"`；`_SYSTEM_PROMPT` 要求只输出 JSON、禁止发明 `segment_id`、禁止用代词做 `speaker_name`，并规定**必须保持【已知对白归属】里的人工修正**。
- `build_analysis_prompt(context, marked_text, segment_list) -> str`：按「前文 / 当前分析块 / 后文 / 活跃角色 / 当前场景 / 叙事状态 / 最近对白 / 记忆 / 对白清单 / 已知对白归属」拼接。`【对白清单】` 固定放在人工归属段之前（**为什么**：自纠错路径按「`【对白清单】` 到结尾」解析映射，位置变了会解析错）。
- `make_llm_caller(settings) -> Callable`：组合 V1 `LLMAnalyzer._call_llm`（JSON 模式 + 4xx 重试），签名 `call(messages, system_prompt="", timeout_sec=120.0) -> dict | list | None`。
- `Analyzer(call_llm, timeout_sec=120.0, system_prompt=_SYSTEM_PROMPT)`；`analyze_chunk(context, marked_text, segment_list) -> dict | None`：解析失败自动用 `_RETRY_PROMPT` 重试一次；`_normalize` 丢弃清单外的 `segment_id`、把 `confidence` 夹到 `[0,1]`。
- `segment_id` 一律由程序注入提示词，LLM 只允许引用——这是后面 validator 能判「伪造 segment_id」的前提。

### `src/analysis_pipeline/resolution.py` — 角色解析

- 词表：`_NON_ENTITY_NAMES`（代词/未知/旁白等）、`_TITLE_WORDS`（称呼）、`_TITLE_SUFFIXES`；正则 `_COLON_SPEAKER_RE`、`_VERB_SPEAKER_RE`、`_TRAILING_VERB_RE`、`_NAME_RE`。默认创建阈值 `_DEFAULT_CREATE_THRESHOLD = 0.8`。
- `is_full_name(name)`（2–4 汉字、非称呼、非代词）、`is_title(name)`、`extract_candidates(text) -> list[dict]`（冒号前缀 0.9 / 说话动词 0.85、称呼词 0.7、词表 0.6，按置信度降序去重）、`select_canonical(names) -> str`（最长全名优先）、`find_alias_conflicts(repo, book_id) -> list[dict]`（同一 alias 归属多个角色）。
- `ResolutionContext(scene_characters=None, recent_speakers=None, active_characters=None)` + `empty()`。
- `CharacterResolver(repo, book_id, create_threshold=0.8)`；`resolve(speaker_name, new_characters=None, first_seen="", confidence=1.0, context=None) -> tuple[int | None, str]`，顺序为：代词（走 `_resolve_pronoun`，用最近说话人兜底，**不注册 alias**）→ alias/角色名精确匹配（命中后可能 `_promote_canonical` 提升更正式的全名）→ 称呼匹配（`_match_title` 用 alias 后缀匹配 + 场景/最近上下文打分，每角色只查一次）→ LLM 声明的新角色（连带写入 `character_aliases`）→ 全名且 `confidence >= create_threshold` 才新建；否则返回 `(None, "")`，即 unresolved。**不确定就不强建角色**是这个模块的核心约定。

### `src/analysis_pipeline/validator.py` — 五级校验

- `ValidationResult(status="ok", issues=[], confidence=0.0)`，带 `ok` / `failed` 属性；状态三档 `ok | low_confidence | failed`。
- `Validator(repo, book_id, confidence_threshold=0.8)`；`validate(known_segment_ids, raw, result) -> ValidationResult`：
  1. JSON/结构：`raw is None` → 直接 `failed`；`block_summary` 缺失记 issue；
  2. 对白：缺/伪造/重复 `segment_id`、缺 `speaker_name`、`confidence` 越界 → 硬失败；
  3. 覆盖：`known_segment_ids - 已分配` 的每个缺失项 → 硬失败；
  4. 角色：新角色是称呼或非全名、新角色已存在 → 记 issue；同一 `speaker_name` 映射到不同 `speaker_id` → 记「ID 不稳定」；
  5. Speaker 语义：`speaker_id` 不存在 → 硬失败；未解析与低置信度计数；
  6. State 冲突（基础版）：`character_updates` 引用未知角色 → 记 issue。
  - 定级：有硬失败 → `failed`；否则平均置信度 < 阈值或未解析比例 > 0.3 → `low_confidence`；否则 `ok`。三档结果都会写 `analysis_results.status`，`low_confidence` 结果保留在库中供局部重分析，只有 `failed` 会在下次全量分析时被重跑（见 `get_done_chunks`）。

### `src/analysis_pipeline/state_manager.py` — 叙事状态与知识落库

- 有界常量：`_ACTIVE_CHARACTER_LIMIT=20`、`_DIALOGUE_LIMIT=10`、`_EVENTS_LIMIT=8`、`_RELATIONSHIP_LIMIT=8`、`_FACTS_LIMIT=20`。
- `StateManager(repo, book_id)`；`update(chunk, context, result) -> NarrativeState`：从上一状态滚动更新——`current_scene_id` 由 `repo.get_scene_by_offset(book_id, chunk.global_start)` 解析，失败沿用旧值；`active_characters` 让本 chunk 说话人排到末尾并截断；`recent_dialogue` 取本 chunk 有文本的对白；`important_facts` 去重后截断。**为什么**：这些字段都会进下一 chunk 的 prompt，必须有界，否则 prompt 会随书增长（Knowledge 只压缩 Context，不真正遗忘）。
- `persist(chunk_id, state)` → `repo.save_narrative_state`（整份状态序列化为 `state_json`）。
- `apply_result_to_kb(chunk, result)`：`facts`/`events` → `memory_items`（每次调用内也用集合去重，避免同一 chunk 的重复条目各插一行）；`relationship_updates` → `relationships`（先按名字查角色，查不到直接跳过）；`character_updates` → `characters` + `character_states`。落库关系时会带 `source_segment_id` = 本 chunk 首个对白段的段行 id（`_first_dialogue_segment_id`），让关系能回溯到证据句。
- `load_state(repo, book_id)`（取最新一条）与 `load_state_at(repo, state_id)`（按 id 取），失败都返回空 `NarrativeState()`。

### `src/analysis_pipeline/memory_manager.py` — 记忆分层与唤醒

- `MemorySnapshot(active_characters=[], retrieved_memory=[])` + `active_ids()`；`_DEFAULT_MAX_LINES = 12`。
- `MemoryManager(repo, book_id, active_character_limit=20, wake_window=5)`；`retrieve(chunk, state, active_characters, max_lines=12) -> MemorySnapshot`：`pinned=1` 的角色常驻 → `_detect_entities` 命中的冷角色唤醒（`_wake_line` 生成描述行并把 `status='active'`、`last_seen` 刷新）→ 追加未在 state 中的 `memory_items`（`item_type=fact/event` 前缀「事实：/事件：」）→ 追加涉及活跃角色的 `relationships` 行。`max_lines` 与 `active_character_limit` 共同限制注入量。
- `after_chunk(chunk_sequence, active_ids)`：刷新出现角色的 `last_seen` / `appearance_count`，把 `pinned=0` 且 `last_seen` 落后 `wake_window` 的角色置为 `cold`（**不删除**）。
- `_detect_entities(chunk, seen_ids)`：实体检测用**名字/规范名/别名在 `chunk.text` 中的子串命中**（对每个角色只索引一次别名表，避免 N+1）。没有向量检索、没有 embedding、没有相似度打分。

### `src/analysis_pipeline/version_manager.py` — 分析版本

- `VersionManager(repo, book_id)`；`create(model_name="", prompt_version=PROMPT_VERSION, analyzer_version=ANALYZER_VERSION, version_name="") -> int`（未给名字时按现有版本数命名 `分析 v{n}`，创建后设为 `books.current_analysis_version_id`）；`finish(version_id, status="done")`；`get_current()`；`list_versions()`。
- `compare(version_a, version_b) -> dict`：按 chunk 解析两个版本的 `result_json`，返回 `{chunk_id: {segment_id: (name_a, name_b)}}`，只含说话人名字发生变化的项——供调 prompt 时对比。

### `src/analysis_pipeline/pipeline.py` — 流水线编排

- `MarkedDialogue(segment_id, text)`；`build_marked_text(chunk_text, paragraphs) -> tuple[str, list[MarkedDialogue]]`：按段落/分段相对偏移在正文里插入 `【对话N】…【/对话】`，同时产出与标记一一对应的对白清单。
- `AnalysisPipeline(repo, call_llm=None, chunk_target_size=5000, chunk_min_size=3000, chunk_max_size=6500, overlap_size=500, scene_confidence_threshold=0.6, timeout_sec=120.0, create_threshold=0.8)`。
- `build_chunks(book_id) -> list[AnalysisChunk]`：`repo.get_segments` → `_segments_to_paragraphs`（按 `(chapter_index, para_index)` 还原段落，段落文本 = 各分段文本拼接，全局区间 = 首段起点..末段终点，任一分段是对白则段落标记为对白）→ `scene_detector.detect` → `chunk_builder.build_chunks`；边界结果缓存在 `self._scene_boundaries`，并把每个 chunk 的 `chapter_id` 校正为 `chapters` 表的真实行 id。
- `run_chunk(chunk, context, version_id=None) -> AnalysisResult`，四个阶段各有 `processing_history` 记录（`analyze` / `resolve` / `validate`）：
  1. `_chunk_paragraphs` 取 chunk 内段落与相对偏移 → `build_marked_text` → `Analyzer.analyze_chunk`；人工归属（`speaker_source='manual'`）以 `dataclasses.replace(context, manual_attributions=manual)` 注入提示词；
  2. `_parse_result` 组装 `AnalysisResult`：场景的 `start_offset`/`end_offset` 直接取 **chunk 区间**，`confidence = 0.4 × location_confidence(规则边界, chunk.global_start) + 0.6 × LLM 自评`；
  3. 每个 LLM 场景存一行 `scenes`，随后逐条对白：`resolve_segment` 找不到就跳过；**`speaker_source == 'manual'` 的对白不覆盖**；其余交给 `CharacterResolver.resolve` 并把 `speaker_id` + 场景 id 写回 `segments`；
  4. `Validator.validate` 定级并 `save_analysis_result`（带 `status` / `confidence` / `version_id`）；最后 `StateManager.apply_result_to_kb` + `update` + `persist`。
- `_recent_speakers(book_id, chunk) -> list[str]`：取**非当前 chunk** 的最近 2 条 `analysis_results`（按 id 倒序）里的说话人名，再追加全部人工指定归属的角色名，最后取末 5 个。为什么取 2 条而不是「前一条」：重分析时当前 chunk 的结果已被清掉，取相邻前序（含旧版本）结果兜底仍能得到正确的上文说话人。
- `_manual_attributions(book_id, chunk) -> list[str]`：chunk 区间内人工指定归属的 `"segment_id → 角色名"` 列表；`_segment_id(row)` 生成 `ch/ p/ s` 形式的稳定 id。

## 6. 存储 `src/storage/`

### `src/storage/repository.py` — `AnalysisRepository`

- 连接：懒连接、`check_same_thread=False`、`row_factory = sqlite3.Row`、`PRAGMA journal_mode=WAL` + `foreign_keys=ON`；**为什么**：分析跑在后台线程（Qt `QThread` 与 Web 的 `threading.Thread`）里，与 UI 线程共享一个连接，因此所有写操作都走 `try / commit / rollback`。`close()` 幂等。
- `_rows(sql, params) -> list[dict]` / `_one(...)`：查询异常打印到 stderr 并返回 `[]` / `None`（**不抛**）——这解释了为什么部分上层代码在库损坏时表现为「空结果」而不是报错。
- 书籍结构：`sync_book_structure(book_id, chapters) -> list[int]`。重解析会 `DELETE FROM chapters WHERE book_id=?`（segments 级联删除）后重建；重建前先 `_capture_segment_attribution`（键为 `(chapter_index, para_index, span_index, text)`，**带 text 是因为重解析后偏移可能微调，用文本保证归属回填到同一段**）与 `_capture_scenes`，重建时回填 `speaker_id`/`scene_id`/`speaker_source` 与原 scenes 行 id。章节全局偏移按各章 `content` 长度累加、章间留 2 个字符（对应 `"\n\n"`）。段落定位用 `content.find(para_text, para_cursor)`，找不到则回退累计游标。
- 读取：`get_chapters`、`get_chapter_by_index`、`get_segments`（join chapters 带 `chapter_index`，按章序+段序）、`get_segments_by_chapter`、`get_dialogue_segments`、`resolve_segment(book_id, segment_id)`（解析 `ch{ch}:p{para}:s{span}` 后按三列查）。
- 归属：`update_segment_attribution(segment_id: int, speaker_id, scene_id=None, source="")` —— 注意第一个参数是 **segments 行 id**，不是字符串 segment_id；`clear_segment_attribution_for_range(book_id, global_start, global_end)` 只清非 `manual` 的行。
- 角色：`get_character_by_name`（`name` 或 `canonical_name`）、`get_character`、`list_characters`、`get_or_create_character(book_id, name, canonical_name="", role_type="未知", first_seen="")`、`update_character(character_id, **fields)`（**白名单 `_CHARACTER_FIELDS` 过滤后拼 SQL，其余字段静默忽略**）、`add_alias` / `get_alias` / `list_aliases`。
- 场景：`save_scene(scene: SceneInfo) -> int`、`get_scenes`、`get_scene`、`get_scene_by_offset(book_id, global_offset)`（`start_offset <= ? AND end_offset > ?` 取首条）、`clear_scenes_for_range`。
- 叙事状态：`save_narrative_state(book_id, chunk_id, state)`（每次 INSERT 新行，因此同一 chunk 会有历史行）、`get_latest_narrative_state`、`get_narrative_state_by_id`、`clear_narrative_state`。
- 结果与历史：`save_analysis_result(book_id, chunk_id, result, status="ok", confidence=0.0, version_id=None)`（每次 INSERT，同一 chunk 可有多个版本的行；读取取第一条，见 `get_analysis_result`）、`clear_analysis_result`、`get_processed_chunks(book_id, status="ok")`、`get_done_chunks(book_id)`（`status != 'failed'`，即 `ok` + `low_confidence` 都算已完成）、`start_stage` / `finish_stage` / `get_processing_history`。
- 角色状态与关系：`upsert_character_state(...)`（实为 INSERT，不去重）、`save_relationship(...)`、`get_relationships`、`get_character_states`。
- 记忆：`upsert_memory_item(item)`（有 `item_id` 则 UPDATE，否则 INSERT）、`get_memory_items(book_id, status="", limit=100)`（按 `priority DESC, id` 排序）。
- 版本：`create_analysis_version(...)`、`get_analysis_versions`、`set_version_status`、`set_book_current_version`、`get_book_current_version`、`get_analysis_results_by_version`。

### `src/storage/migrations.py` — 幂等迁移

- `CURRENT_VERSION = 3`；`migrate(conn) -> int` 读 `PRAGMA user_version`：`< 1` 时 `executescript(_V2_TABLES)` + 逐列 `_ensure_column` 并置 1；`< 2` 时补 `segments.speaker_source` 并置 2；`< 3` 时建 `scene_characters`（场景↔角色关联）并置 3。前提是 V1 表已由 `CharacterStore.init_db()` 建好；本模块不依赖 `character_store`，可对任意连接执行。
- 只增不改：新表用 `CREATE TABLE IF NOT EXISTS`，新列用「列名守卫 + `ALTER TABLE ADD COLUMN`」，V1 旧库（`books`/`characters`/`voice_map`/`settings`）原样保留。

## 7. 角色引擎 `src/character_engine/`

### `src/character_engine/llm_analyzer.py` — LLM 调用层（V1，V2 复用）

V2 之后本模块只保留三件事：`CharacterProfile` 数据类、底层调用、宽松 JSON 解析。**`identify_speakers` / `normalize_speakers` / `collect` / `analyze_characters` 已不在本模块中**（说话人识别与角色聚合已下沉到 `analysis_pipeline`，称呼归一化被 `resolution` 取代）。

- `CharacterProfile(name, gender="未知", age_group="未知", personality=[], role_type="未知", speaking_style="", summary="", voice_id="")`。
- `LLMAnalyzer(settings)`；`probe_ollama() -> bool`（GET `localhost:11434/api/tags`，5s 超时，结果缓存并收集可用模型）；`_resolve_ollama_model()`（优先配置模型，过滤 `vl/vision/clip/llava/minicpm-v` 等视觉模型，按 `qwen2.5 → qwen2 → qwen → llama3-chinese → yi → llama3 → gemma2 → mistral` 顺序挑，兜底 `qwen2.5:7b`）。
- `_call_llm(messages, system_prompt="", timeout_sec=60.0) -> dict | list | None`：按 `llm_mode` 路由；`ollama` 分支先探测，不可用抛 `RuntimeError("Ollama 不可用：…")`；`cloud` 分支缺端点或密钥抛 `RuntimeError("云端 API 未配置：…")`。
- `_call_ollama`：POST `/api/chat`，`"format": "json"`（需 Ollama ≥ 0.3.4）。
- `_call_cloud_api`：**恒带** `response_format={"type":"json_object"}`，仅当返回 4xx 时去掉该字段重试一次；超时等其他错误不重试、返回 `None` 交给上游自纠错。
- `_parse_json_response(text)`：直接 `json.loads` → 去 markdown 围栏 → 正则提取数组 → 正则提取对象，全失败返回 `None` 并打印调试信息。

### `src/character_engine/character_store.py` — V1 持久化

- `CharacterStore(db_path)`：同 `AnalysisRepository` 的连接策略（WAL + 外键 + `check_same_thread=False`）。`init_db()` 建 V1 四表并做「多引擎支持」列迁移（`voice_map.driver`、`characters.driver`、`voice_map.voice_params`、`characters.voice_params`），最后调用 `storage.migrations.migrate`。
- 角色画像：`save_characters(book_id, profiles)`（**先 DELETE 全部再插入，会丢角色 id 与关联**，V1 语义）、`upsert_character_profile(book_id, profile) -> int`（按 `name`/`canonical_name` 幂等更新或插入，`canonical_name` 为空时才填，**保留 id 与 aliases/segments 关联**——V2 走这条）、`get_characters(book_id)`（把 `personality` / `voice_params` 解析为 Python 对象，解析失败给空值）。
- 音色：`update_character_voice(book_id, speaker_name, voice_id, driver="edge-tts", voice_params=None)`（同时更新 `characters` 与 `voice_map`，`voice_map.character_id` 用子查询按名字定位）、`get_voice_map(book_id) -> dict[str, dict]`（**始终包含 `_narrator_` 键**，缺失时从 settings 兜底 `zh-CN-XiaoxiaoNeural` / `edge-tts`；查询异常时也返回只含 `_narrator_` 的兜底字典）、`save_voice_map(book_id, voice_map)`（先清空该书再写；兼容 `speaker -> voice_id` 裸字符串旧格式）。
- 设置：`get_setting(key, default="")`（密钥键先走 `secret_store`，命中即返回）、`set_setting(key, value)`（密钥键写入 secret store 并从 settings 表删除同名行）、`get_all_settings()`（合并 settings 表与密钥，密钥非空才覆盖）。
- 书籍：`add_book(book_id, title, filepath) -> bool`（id 已存在返回 `False`）、`get_books()`（按 `created_at DESC`）、`get_book`、`delete_book`（手写删 voice_map → characters → books，**V2 子表靠外键 `ON DELETE CASCADE` 级联**）、`update_position(book_id, chapter, chunk)` / `get_position(book_id) -> tuple[int, int]`（以 `"章,句"` 文本存储）。
- `close()`。

### `src/character_engine/voice_mapper.py` — 角色→音色

- `assign_voice(profile, available_voices, used_voices, driver_id="edge-tts") -> tuple[str, str, dict | None]`：先筛 `locale` 以 `zh-` 开头的音色 → 按性别（`男→Male` / `女→Female`）→ 按年龄段（`少年→None`、`青年→YoungAdult`、`中年→Adult`、`老年→Senior`）→ 优先未占用音色 → 兜底第一个中文音色（无中文音色则取音色表第一项 / `zh-CN-XiaoxiaoNeural`）。`driver_id == "mimo"` 时自动生成 `voice_params={"voice_description": ...}`。
- `assign_narrator_voice(settings, available_voices, driver_id="edge-tts") -> tuple[str, str, dict | None]`：从 `narrator_voice` 取，非法则回退默认；mimo 时透传 `narrator_voice_params` 里的 `voice_description`。

### `src/character_engine/voice_design.py` — 音色描述

- `build_voice_description(profile) -> str`：**纯模板拼接，不调 LLM**。由「一位{年龄}的{性别}性」+ 说话风格 + 前两个性格标签拼成，末尾追加 `summary`；无有效信息返回空串。结果供 MiMo `mimo-v2.5-tts-voicedesign` 使用。

## 8. 语音合成 `src/tts_engine/`

### `src/tts_engine/segment_builder.py` — 合成单元构建

- `ChunkInfo(text, voice_id, char_start, char_end, mp3_path="", duration_ms=0.0, ready_event=threading.Event(), driver_id="", voice_params=None, speaker="", failed=False)`。
- `build(dialogue_segments, voice_map, char_offset=0) -> list[ChunkInfo]`：逐段按说话人查音色（`voice_map` **必须含 `_narrator_`**，否则 `KeyError`；无说话人的段用旁白音色）→ 相邻「同音色且同说话人」合并 → `len(text) > 200` 时 `_split_long_text` 在 `，；。！？、：` 处切分（目标 100–200 字符，单句超长按字符硬切）。
- `char_offset` 由调用方维护：桌面端 `PlaybackController.load_chapter` 用「上一段最后 chunk 的 `char_end + 1`」（+1 对应段落间 `\n`），Web 端 `reader_service` 按段单独 `build(..., char_offset=0)` 并另记 `paraIndex`——两端的 chunk 偏移坐标系不同（见 §10）。
- `build` **不设置** `driver_id` / `voice_params`（保持默认空值）；桌面端由 `PlaybackController._attach_chunk_voice_meta` 按 `chunk.speaker` 回填，Web 端把 driver/voiceParams 放在章节视图的 chunk JSON 里。

### `src/tts_engine/cache_manager.py` — 音频缓存

- `CacheManager(cache_dir, max_size_mb=500, file_ext="mp3")`，内部 `threading.Lock`。
- `get_cache_key(text, voice, speed, driver_id="edge-tts", voice_params=None) -> str`：`md5(f"{driver_id}|{voice}|{json(voice_params, sort_keys=True)}|{text}|{speed:.1f}")`。**为什么**：驱动 id 与音色参数进键，切换引擎或改 voicedesign 描述后绝不会复用旧音频；`sort_keys=True` 保证参数顺序不影响键。
- `get_cached_path(...)` → 期望路径；`_candidate_paths(...)` → 期望路径 + 同键 `.wav` 兄弟文件（MiMo 在 ffmpeg 缺失时的降级产物）；`exists(...)`、`get_or_synthesize(text, voice, speed, synthesize_fn, driver_id="edge-tts", voice_params=None) -> str | None`（加锁查缓存 → `time.sleep(0.1)` → 调 `synthesize_fn(text, voice, path, voice_params)` → 返回实际落盘路径）、`clear_cache()`、`get_cache_size_mb()`。
- `enforce_size_limit()`：按 `st_atime` 从旧到新删除直到总量 ≤ `max_size_mb`。`_is_cache_file(entry)` 认为「配置扩展名」与 `.wav` 都属于本缓存。
- 上限**是软约束**：只有 `tts_engine/preloader.py` 的合成循环、`GET /api/cache/info`、GUI 保存设置三处会触发淘汰，没有常驻容量守卫。

### `src/tts_engine/preloader.py` — 共享合成循环

- `synthesize_range(chunks, start_index, cache_manager, driver_manager, default_driver_id="edge-tts", *, speed=1.0, preload_count=5, on_ready=None, on_failed=None, is_cancelled=None, inter_chunk_sleep=0.15, read_duration=_mutagen_duration) -> None`：处理 `[start_index, start_index + 1 + preload_count)` 窗口；已失败 → `on_failed`；已就绪 → `on_ready`；否则按 `_resolve_driver`（`getattr(chunk, "driver_id", "") or default_driver_id`，找不到驱动再回退当前驱动）调 `cache_manager.get_or_synthesize`，成功后写 `chunk.mp3_path` + `duration_ms`（按扩展名分派 mutagen MP3/WAVE）+ 置 `ready_event`。**每次实际合成后调用 `cache_manager.enforce_size_limit()`**（异常被吞，淘汰失败不影响播放）。
- 桌面端 `player/chunk_queue.py` 与 Web 端 `src/server/playback.py` 都走这一个函数，避免两份语义漂移。

### `src/tts_engine/voice_registry.py` — Edge TTS 音色表

- 内置 29 个中文音色（普通话 / 粤语 / 台湾国语 / 辽宁话 / 陕西话），每项 `{name, gender, locale, age_group, description}`。
- `get_voices()`（返回副本）、`get_default_narrator_voice()` → `zh-CN-XiaoxiaoNeural`、`get_voice_by_name(name)`。

### `src/tts_engine/edge_tts_client.py` — edge-tts 客户端

- `async synthesize(text, voice, output_path, retries=3) -> bool`：`edge_tts.Communicate(...).save()`，失败按 `2 ** attempt` 秒退避重试。
- `synthesize_sync(text, voice, output_path, retries=3) -> bool`：每次调用新建/关闭一个事件循环，供工作线程同步调用。

### `src/tts_engine/audio_converter.py` — ffmpeg 转码

- `wav_to_mp3(wav_path, mp3_path, ffmpeg_path="ffmpeg") -> bool`：`subprocess.run([ffmpeg, -y, -i, wav, -codec:a, libmp3lame, -q:a, 2, mp3], timeout=180)`；`ffmpeg_path` 为空则用 PATH 中的 `ffmpeg`；返回码非 0 / 文件不存在或为空 → `False`；`FileNotFoundError`、`TimeoutExpired` 也返回 `False`。

### `src/tts_engine/drivers/base.py` — 驱动抽象

- `TTSDriver(ABC)`：类属性 `id=""`、`display_name=""`、`output_format="mp3"`、`requires_api_key=False`；构造参数 `get_settings: Callable[[str, str], str] | None`；抽象方法 `get_voices() -> list[dict]`、`get_default_narrator_voice() -> str`、`synthesize(text, voice, output_path, voice_params=None, retries=3) -> bool`；`is_available() -> bool` 默认 `True`。

### `src/tts_engine/drivers/manager.py` — 驱动注册表

- `DEFAULT_DRIVER_ID = "edge-tts"`，设置键 `tts_driver`。
- `DriverManager(get_settings=None, set_settings=None)`；`register(driver)`（同 id 覆盖）、`list_drivers()`、`get_driver(driver_id)`、`get_current_driver()`（读设置，缺失/未知则回退 `edge-tts`，再回退任意一个）、`set_current_driver(driver_id) -> bool`（不存在返回 `False`，否则写回设置）。

### `src/tts_engine/drivers/edge_tts_driver.py` — Edge TTS 驱动

- `id="edge-tts"`、`display_name="Edge TTS"`、`output_format="mp3"`、`requires_api_key=False`；`get_voices` / `get_default_narrator_voice` 委托 `voice_registry`，`synthesize` 委托 `synthesize_sync`（**忽略 `voice_params`**）。

### `src/tts_engine/drivers/mimo_driver.py` — MiMo TTS 驱动

- `id="mimo"`、`display_name="MiMo TTS"`、`output_format="wav"`、`requires_api_key=True`；`_API_URL = "https://api.xiaomimimo.com/v1/chat/completions"`，模型 `mimo-v2.5-tts`（内置音色）与 `mimo-v2.5-tts-voicedesign`（音色描述）。
- `is_available()`：`get_settings("mimo_api_key", "")` 非空。
- `synthesize(...)`：未配密钥直接返回 `False`；`_request_audio` 按 `voice_params["voice_description"]` 是否有值选择模型与消息结构，返回 base64 解码后的 WAV 字节；失败退避重试；随后写临时 WAV → `wav_to_mp3`（ffmpeg 路径取设置 `ffmpeg_path`）；**转码失败时把临时文件重命名为同键 `.wav` 并返回 `True`**（降级保留 WAV）。
- 音色设计模式把描述和正文分别传给 `user` 与 `assistant`，关闭 `optimize_text_preview`，保留原文。旧音色设计缓存会在再次播放时重新合成。
- 内置音色按官方目录提供 `mimo_default`、`冰糖`、`茉莉`、`苏打`、`白桦`、`Mia`、`Chloe`、`Milo` 和 `Dean`。

### `src/tts_engine/drivers/__init__.py` — 驱动工厂

- `create_driver_manager(get_settings=None, set_settings=None) -> DriverManager`：注册 `EdgeTTSDriver` + `MiMoTTSDriver`。`tts_engine/__init__.py` 另导出 `get_voices` / `CacheManager` / `ChunkInfo` / `build` 等常用符号。

## 9. 播放层（桌面端，历史存档；P5-06 已删除）`src/player/`

### `src/player/playback_controller.py` — 播放状态机（QObject）

- 信号：`chunk_changed(int,int)`、`state_changed(bool,bool)`、`chapter_changed(int,int)`、`progress_updated(int,int)`、`playback_finished()`、`playback_error(str)`。
- `configure(cache_manager, driver_manager, default_driver_id="edge-tts")`；`load_chapter(chapter_index, chapter_text, voice_map, paragraph_dialogue_segments, total_chapters=1, voice_meta=None)`：逐段 `build` 累积 chunks（`char_offset` 取上一段最后一个 chunk 的 `char_end + 1`），再 `_attach_chunk_voice_meta` 按 `chunk.speaker` 回填 `driver_id`/`voice_params`（**为什么按说话人而不是按 voice_id**：多个角色可能共享同一音色——MiMo 只有一个内置音色——按音色查会把 voicedesign 描述串到别的角色身上）。
- 控制：`play` / `pause` / `stop` / `next_chunk` / `prev_chunk` / `seek_to_chunk` / `set_speed`（仅非播放时生效）/ `set_volume`。
- 曲目结束检测用自定义 pygame 事件 `USEREVENT + 1` + 100ms `QTimer` 轮询；未就绪的 chunk 由 `_waiting_start` + 250ms 等待定时器（`_WAIT_POLL_MS`）驱动，就绪回调或轮询任一命中即起播；`_clear_music_end_events()` 在 stop/seek 后清掉陈旧结束事件，避免上一句的结束事件自动推进新播放。

### `src/player/chunk_queue.py` — 后台合成队列（QThread）

- 信号 `chunk_ready(int)` / `chunk_failed(int)` / `finished()`；`configure(chunks, start_index, speed, cache_manager, driver_manager, default_driver_id="edge-tts", preload_count=5)`；`cancel()` 置取消标志；`run()` 直接转调 `tts_engine.preloader.synthesize_range`（`inter_chunk_sleep=0.15`，时长读取 `_read_duration` 按扩展名分派 mutagen）。

### `src/player/audio_player.py` — pygame 封装

- `set_chunks(chunks)`；`play_chunk(chunk_index) -> bool`：**非阻塞**——chunk 已失败、`ready_event` 未置位、`mp3_path` 为空或文件不存在都立即返回 `False`，交由上层等待；`pygame.error`（损坏/无法解码）会置 `chunk.failed = True` 并返回 `False`。`pause` / `unpause` / `stop` / `set_volume(0..1)`；只读属性 `current_chunk_index` / `is_paused` / `is_stopped`。

## 10. 服务端 `src/server/`

### `src/server/bootstrap.py` — 路径注入

- `ensure_paths()`：把 `repo_root/src` 与 `repo_root` 插入 `sys.path`（重复调用安全）。为什么需要：`src/` 内全部使用 `from config import ...` / `from character_engine import ...` 这类**不带包前缀**的导入，任何直接运行入口（`python -m src.server.run`、`scripts/dev_server.py`、uvicorn 直启）都必须先注入。

### `src/server/config.py` — 运行配置

- `get_repo_root() -> Path`（`src/server` 的上三级）、`get_web_dist_dir() -> Path`（`web/dist`）。
- `@dataclass ServerConfig(host="127.0.0.1", port=8765, token="", open_browser=False, data_dir=get_app_data_dir())`；`set_config(config)` / `get_config()` 操作模块级单例。

### `src/server/auth.py` — token 校验

- `require_token(request, token=Query(default=None))`：token 取 `X-Auth-Token` 头或 `token` 查询参数；配置 token 为空时**放行**（开发期裸连）；比较用 `hmac.compare_digest`。`Auth = Depends(require_token)` 是便捷别名。

### `src/server/hub.py` — SSE 事件 hub

- `EventHub(max_queue=200)`：`subscribe()`（须在事件循环线程调用）、`unsubscribe(q)`、`publish(event, data)`（**线程安全**：投递经 `loop.call_soon_threadsafe` 调度回订阅者的事件循环，因此后台线程可直接广播）、`stream()` 上下文管理器。
- 队列满时丢最旧一条（慢客户端只影响自己，不阻塞广播方）；`format_sse(payload)` 生成 `event: <name>\ndata: <json>\n\n`；`iterate_events()` 15 秒无事件时发 `: keepalive\n\n`。
- 模块级单例 `get_hub()`。

### `src/server/deps.py` — 进程级单例

- `AppDeps`：`store` / `driver_manager` / `current_driver_id` / `cache_manager` / `analysis_service` / `analysis_repo` / `playback`。
- `init_deps(db_path=None, cache_dir=None, store=None) -> AppDeps`：关闭旧 repo → 建/复用 `CharacterStore` 并 `init_db()` → `create_driver_manager(store.get_setting, store.set_setting)` → `CacheManager(cache_dir or get_cache_dir(), max_size_mb=_cache_limit_mb(store))` → 新建 `AnalysisRepository` 与 `AnalysisService.build(...)` → 新建 `PlaybackSession(emit=get_hub().publish)` 并 `configure`，最后把 `store` 挂到会话上用于 ack 时写进度。
- `_cache_limit_mb(store)`：读 `cache_size_limit_mb`，解析失败或 ≤0 一律回落 500——**为什么**：脏设置把上限设成 0 会在下一次淘汰时删光刚合成的音频。
- `get_deps()`：未初始化时按默认数据目录惰性初始化；`reset_deps()`：测试用，停播放、关连接、清空单例。

### `src/server/reader_service.py` — 章节视图契约（Web 数据源）

- `BookData(book_id, title, chapters, total_chapters, voice_map, voice_meta, position, characters)`。
- `ReaderService(deps=None)`（缺省取 `get_deps()`），方法 `open_book(book_id) -> BookData`（文件丢失抛 `FileNotFoundError`）、`chapter_titles(book_id)`、`build_chapter_view(book_id, chapter_index) -> dict`。
- `build_chapter_view` 返回形状：`{bookId, chapterIndex, title, totalChapters, paragraphs:[{paraIndex, text, segments:[{start,end,kind,speaker,speakerId}]}], chunks:[{index, paraIndex, start, end, text, driver, voiceId, voiceParams}]}`。
- **坐标约定（与 GUI 不同）**：`segments` 的 `start/end` 与 `chunks` 的 `start/end` 一律是**段内相对偏移**；chunk 由「逐段 `build(segs, voice_map, 0)` + 记 `paraIndex`」产生，因此全局唯一的 `index` 用于定位、`paraIndex + 段内偏移` 用于渲染。为什么能这样做：`extract_spans` 经 `_validate_segments` 保证「分段文本拼接 == 段落原文」，段内偏移对原文与对重建文本一致。
- speaker 富化：`_load_speaker_map` 查 `segments`（join `characters`，显示名取 `canonical_name` 优先）得到 `(para_index, dialogue_relative) -> info`，对白段按**段内对白序号**（从 0 起）对齐——与 `segments.span_index` 同口径（旁白记 `-1`，不入 map），未分析或查询异常返回空 map（前端显示「角色：未知」）。
- 音色上下文：`_resolve_voice_map` 以 `_load_narrator_default`（settings → 驱动默认）建立 `_narrator_` 项，再合并 `store.get_voice_map(book_id)` 得到 `voice_map`（speaker→voice_id）与 `voice_meta`（speaker→{driver, voice_params}）。

### `src/server/playback.py` — 无头播放会话

- `SessionChunk(index, para_index, start, end, text, driver_id, voice_id, voice_params=None, speaker="", mp3_path="", failed=False, duration_ms=0.0, ready_event=threading.Event())`；`from_view(c)` 由章节视图字典构造。**字段名必须是 `driver_id`**：预载核心按 `getattr(chunk, "driver_id", "")` 解析驱动，改名会静默回落默认引擎。
- `chunks_from_view(view) -> list[SessionChunk]`。
- `PlaybackSnapshot(loaded, book_id, chapter_index, chapter_title, chunk_index, total_chunks, playing, paused, waiting, speed, volume, error)` + `to_dict()`（键名为前端使用的驼峰形式）。
- `PlaybackSession(emit=None, start_preload=None)`：`configure(cache_manager, driver_manager, default_driver_id)`、`load_chapter(book_id, chapter_index, chapter_title, chunks, speed=None)`、`play/pause/stop/next_chunk/prev_chunk/seek_to_chunk/set_speed/set_volume`、ack 入口 `ack_chunk_started(index)`（写进度并广播 `progress_updated`）、`ack_chunk_ended(index)`（序号不符视为陈旧事件忽略；到末尾则收尾）、`ack_audio_error(index, message="")`、`snapshot()`、`audio_path(index)`（未就绪/越界返回 `None`，端点据此回 404 pending）。
- 事件（经 `emit` → SSE hub）：`play{index,url,rate}`、`pause`、`resume`、`stop`、`buffering{index}`、`ready{index}`、`chunk_changed{index,paraIndex,start,end}`、`progress_updated{index,total}`、`state_changed{playing,paused}`、`playback_finished`、`playback_error{message}`；客户端 ack 回注 `chunk_started` / `chunk_ended` / `audio_error`。服务端只做「排序 / 预载 / 何时请客户端播放」的决策，音频播放与节奏在浏览器里。
- 预载线程由 `_default_start_preload` → `synthesize_range(..., inter_chunk_sleep=0.0, read_duration=None)` 启动；`stop_locked()` 清播放态并取消预载（调用方须持锁）。

### `src/server/analysis_jobs.py` — 后台分析任务

- `AnalysisJob(kind: "full"|"reanalyze", book_id, segment_ids=[], status="running", current, total, message, error, cancel_event, cancel_requested, result_count)`；`AnalysisJobManager(emit, deps_provider, service_factory=None)`：`start_full(book_id)`、`start_reanalyze(book_id, segment_ids)`（已有 running 任务时抛 `RuntimeError`）、`cancel()`、`status()`，执行在独立 `threading.Thread`。
- 事件：`analysis_progress{bookId,current,total,message}`、`analysis_status{state,...}`、`analysis_done{bookId,kind}`、`characters_updated{bookId}`、`chapters_changed{bookId}`。
- 完成回填 `_apply_analysis_results`：跳过已有 `voice_id` 的角色（保留人工选择）、用 `assign_voice` 补空缺（`used_voices` 去重）、`upsert_character_profile`、写结构化 `voice_map`（含 `_narrator_`）、广播 `characters_updated` / `chapters_changed`，并让同书的播放会话**就地重建计划**（`PlaybackSession.invalidate_plan`：保留书/章/句序号，按新音色重建 `chunks`）后广播 `playback_plan_invalidated`；**不卸载会话**——`unload()` 会让前端本地快照仍报 `loaded=true`，下一次点击定位直接 400「chunk 越界」。
- 模块级 `get_manager()` / `reset_manager()`。

### `src/server/preloader.py` — 服务端预载转发

- 只有一行转发：`from tts_engine.preloader import synthesize_range`，`__all__ = ["synthesize_range"]`。真正的循环在 `tts_engine/preloader.py`；本模块保留为服务端侧的引用点。

### `src/server/app.py` — FastAPI 应用工厂

- `create_app(config=None, db_path=None, cache_dir=None) -> FastAPI`：`lifespan` 里调 `init_deps`；关掉 `docs_url`/`redoc_url`/`openapi_url`（本地单机服务不暴露 schema）；挂 8 个 router；`/api/health`（无需鉴权，返回 `{status, driver, db}`，供 `run.py` 探测就绪）；`/api/events`（`StreamingResponse(iterate_events())`，token 走查询参数）；`web/dist` 存在时挂 `/assets` 静态目录并注册 catch-all：`api/` 前缀一律 404，其余路径先做 `resolve()` 前缀校验防目录穿越，命中文件回文件、否则回 `index.html`（SPA history 回退）。
- `create_dev_app() -> FastAPI`：供 `scripts/dev_server.py` 使用；配置单例已有 token 时沿用，否则生成 `ServerConfig(host="127.0.0.1", port=8765, token=<随机>, open_browser=False)`。

### `src/server/run.py` — Web 版入口

- `_pick_free_port() -> int`（bind 端口 0 取实际端口）、`_probe_ready(url, token, timeout=30.0) -> bool`、`_health_url(url) -> str`（去掉查询串与末尾斜杠，避免拼出 `//api/health`）、`_open_browser_soon(url, token)`、`main(argv=None) -> int`。
- `main` 的参数只有 `--port`（0=自动）、`--no-browser`、`--token`；之后 `set_config` → `create_app` → 组装 `http://127.0.0.1:<port>/?token=<token>` → 自动开浏览器或把地址打到 stderr → `uvicorn.run`。**模块 docstring 提到的 `--db` 参数并不存在**。

### `src/server/endpoints/` — 8 组路由

`endpoints/__init__.py` 只有一行 docstring。其余 8 个模块：

| 文件 | 前缀 | 路由 |
|---|---|---|
| `books.py` | `/api/books` | `GET ""`（列表，position 拆成 `chapterIndex`/`chunkIndex`）、`POST /import`（multipart，仅 `.txt`，空文件 400，写入 `books/<uuid>.txt`）、`GET /{book_id}`、`PUT /{book_id}/position`、`DELETE /{book_id}`（停同书会话、删文件与记录） |
| `chapters.py` | `/api/books` | `GET /{book_id}/chapters`（列表 + 当前 `chapterIndex`）、`GET /{book_id}/chapters/{chapter_index}`（章节视图，`Path(ge=0)`） |
| `characters.py` | `/api` | `GET /books/{book_id}/characters`、`PUT /books/{book_id}/characters/{character_id}/voice`（写库 + 播放中则停播）、`POST /books/{book_id}/segments/{segment_id}/speaker`（`mode=character/new/clear`，写 `speaker_source='manual'`，随后广播 `characters_updated` + `chapters_changed`） |
| `playback.py` | `/api` | `POST /playback/{load,play,pause,stop,next,prev,seek,speed,volume}`、`POST /playback/ack/{chunk-started,chunk-ended,audio-error}`、`GET /playback/state`、`GET /audio/books/{book_id}/chapters/{chapter_index}/chunks/{index}`（未就绪回 404 `{"pending": true}`，按扩展名给 media type）；`seek` 在会话未装载章节时回 409「未加载章节」，只有真正越界才回 400，且消息带 `index` 与本章句数 |
| `analysis.py` | `/api/analysis` | `POST /start`、`POST /reanalyze`（`segmentIds` 空 → 400）、`POST /cancel`、`GET /status`；已有 running 任务时 409 |
| `settings.py` | `/api/settings` | `GET ""`（密钥永不明文：回空串 + `has_mimo_api_key`/`has_llm_api_key`）、`PUT ""`（空值=清除密钥；`tts_driver` 变更时重配会话并停播；广播 `settings_changed`）、`POST /llm/test`（`ollama` 探测 `localhost:11434/api/tags`；`cloud` 发一次 `max_tokens=1` 的 chat 请求，404 时给「需要完整 /chat/completions 地址」提示） |
| `voices.py` | `/api/voices` | `GET ""`（当前驱动 + 各驱动 `{id, voiceCount, defaultNarratorVoice}`）、`GET /{driver_id}`（该驱动 `voices`） |
| `cache.py` | `/api/cache` | `GET /info`（**先 `enforce_size_limit()` 再统计**，`dir`/`files`/`sizeMb`/`maxSizeMb`）、`POST /clear` |

全部路由都挂 `Depends(require_token)`（`/api/health` 除外）。

## 11. 界面层（桌面端，历史存档；P5-06 已删除）`src/ui/`

### `src/ui/main_window.py` — 主窗口与业务编排

- 线程类：`CharacterAnalysisWorker(QThread)`（信号 `finished(list, list)` / `error(str)` / `progress(int,int,str)`，调 `service.analyze_book(book_id, progress_cb, cancel_event)`）、`ReanalysisWorker(QThread)`（调 `service.reanalyze_range(book_id, segment_ids=...)`）。
- `MainWindow`：自建 `CharacterStore` / `DriverManager` / `CacheManager` / `PlaybackController`；菜单为「文件（导入/返回书架/退出）、角色（分析角色）、视图（显示分段结构）、设置（偏好设置）」；布局是 `QSplitter` 三栏（章节列表 | 阅读区 | 角色面板）+ 书架页 + 控制条 + 状态栏。
- `_open_book`：`encoding.load` → `chapter.split` → 空行切段 → 段长 ≥5 才 `extract_spans`，逐章缓存分段；装载 voice_map/voice_meta（`_get_narrator_default` 解析旁白），恢复 `get_position` 指定章节。
- `_build_display_from_segments`：由分段文本**重建展示文本并推算全局偏移**，段落间以 `\n` 连接、偏移加 1——与 `build()` 使用的 `char_offset` 口径一致，这是播放高亮能对齐的前提。
- `_load_speaker_map`：读 V2 落库的 `segments.speaker_id` join `characters` 显示名，键为 `(para_index, span_index)`（与 DB 的段内对白序号一致），`_enrich_segment_speakers` 把它合并为四元组供悬停/右键显示角色。
- `_on_analysis_finished`：用 `assign_voice` 分配音色 → `upsert_character_profile`（不删重建，保留 id 与关联）→ `update_character_voice` → 重建 `_voice_map`/`_voice_meta` → `save_voice_map`（结构化，含旁白）→ 刷新角色面板与当前章。
- `_on_speaker_assign_requested`：`_display_para_span(offset)` 定位 `(para_index, 段内对白序号)` → `resolve_segment` → `SpeakerAssignDialog` → `update_segment_attribution(source="manual")`（新建角色走 `get_or_create_character`）。
- `_show_settings` 之后 `_apply_driver_switch`（切引擎并停播重配）+ `_apply_cache_limit`（把 `cache_size_limit_mb` 写回运行中的 `CacheManager` 并立即淘汰）；`closeEvent` 保存阅读进度。
- `ReaderView.chunk_clicked` 信号未被本窗口连接（点击正文定位播放这条链路在桌面端未接线），Web 端有对应实现。

### `src/ui/bookshelf.py` — 书架

- `BookshelfWidget`：持有独立 `CharacterStore`，`refresh()` 列出书籍（tooltip 显示路径与 id），双击发 `book_selected(str)`。

### `src/ui/chapter_list.py` — 章节目录

- `ChapterListWidget`：`set_chapters(titles)`（显示 `序号. 标题`）、`set_current(index)`；单击/双击分别发 `chapter_clicked(int)` / `chapter_double_clicked(int)`。

### `src/ui/reader_view.py` — 阅读区

- `ReaderView(QPlainTextEdit)`：只读、微软雅黑 12pt。信号 `chunk_clicked(int)` / `reanalyze_requested(int)` / `speaker_assign_requested(int)`。
- `set_text(text)` 清空并重设内容；`set_segments(segments)` 接受三元组或「三元组 + 角色名」四元组，用 `ExtraSelection` 上底色（对白浅蓝、旁白浅灰），越界区间被丢弃；`set_show_segments(bool)` 切换叠加显示；`highlight_chunk(char_start, char_end)` 叠一层黄底加粗（在分段底色之上）。
- 鼠标悬停显示「角色：X / 角色：未知」；右键菜单在对白段提供禁用项「角色：X」+「指定角色…」，并恒提供「重新分析此处」；`_find_chunk_at_pos` 用二分查找定位 chunk。

### `src/ui/control_bar.py` — 控制条

- 信号 `play_clicked` / `pause_clicked` / `stop_clicked` / `prev_clicked` / `next_clicked` / `speed_changed(float)` / `volume_changed(float)`；播放按钮按状态在播放/暂停/继续之间切换；速度滑杆 50–200（=0.5x–2.0x，**播放中禁用**）、音量滑杆 0–100；`set_state(playing, paused)`、`set_progress(chunk_index, total)`（显示「第 N 句 / 总句数」）。

### `src/ui/character_panel.py` — 角色面板

- `sort_characters(characters) -> list[dict]`：旁白/叙述者（名字或 `role_type` 命中词表）排最前 → `role_type == "主角"` → 其余按名字稳定排序。
- `CharacterPanel(available_voices, current_driver_id="edge-tts")`：信号 `voice_changed(str, str, str, object)` = `(speaker, driver, voice_id, voice_params)`；列表显示 `姓名 [性别·角色类型]`，详情区显示性别/年龄段/角色类型/说话风格/简介 + 音色下拉；当前驱动为 `mimo` 时显示「音色描述 (MiMo voicedesign)」输入框，并把它作为 `voice_params={"voice_description": ...}` 一并发出。`set_driver(driver_id, voices)` 供切换引擎后刷新。

### `src/ui/settings_dialog.py` — 偏好设置

- `SettingsDialog(store, driver_manager)`，三个 Tab：
  - **LLM 模型**：Ollama/云端切换按钮、测试连接、云端端点/密钥/模型。云端连接测试走 `_CloudProbeWorker(QThread)` 真发一次 `max_tokens=1` 请求（404 给「需要完整 /chat/completions 地址」提示）。
  - **语音合成**：TTS 引擎下拉（选中 `mimo` 时显示密钥输入与提示）、ffmpeg 路径、旁白引擎/语音/音色描述（`narrator_*` 设置）、默认播放速度。
  - **缓存**：上限 `QSpinBox`（50–5000 MB）、显示文件数与占用（`showEvent` 时统计）、清空缓存（直接删 `cache` 目录下 `.mp3`/`.wav`）。
- `_save_and_accept` 写入 `llm_mode/llm_endpoint/llm_api_key/llm_model`、`tts_driver/mimo_api_key/ffmpeg_path`、`narrator_driver/narrator_voice/narrator_voice_params`、`default_speed`、`cache_size_limit_mb`（密钥键经 `CharacterStore` 自动路由到 secret store）。

### `src/ui/speaker_assign_dialog.py` — 指定角色对话框

- `SpeakerAssignDialog(characters, current_speaker_id=None)`：列表按 `sort_characters` 排序并高亮当前角色，另有新角色名输入框与「清除角色」按钮；`choice() -> tuple[str, object] | None`，取值为 `("character", id)` / `("new", name)` / `("clear", None)`。

## 12. 前端 `web/`

### `web/src/api/client.ts` — HTTP 客户端

- `captureToken()`：首次加载吸收 URL 上的 `?token=`，存入 `localStorage['xmod-aae.token']`，并用 `history.replaceState` 从地址栏抹掉（**为什么**：token 是一次性访问凭据，留在地址栏会进历史记录/截图）。
- `getToken()`、`class ApiError extends Error {status}`、`apiGet` / `apiPost` / `apiPut` / `apiDelete` / `apiUpload`（统一在 `/api` 前缀、带 `X-Auth-Token`、非 `FormData` 请求体自动加 JSON 头、错误时优先取响应体的 `detail`）。
- `withToken(url)`：给媒体 URL 补 `token` + `contract` 两个**查询参数**（`<audio src>` 发不出自定义请求头）。缺 `contract` 时版本守卫直接 409，浏览器只报「Failed to load because no supported source was found」——试听与正文播放会全部无声。

### `web/src/api/sse.ts` — SSE 接入

- `EventName` 联合类型列出全部事件名（`play`/`buffering`/`ready`/`pause`/`resume`/`stop`/`chunk_changed`/`progress_updated`/`state_changed`/`playback_finished`/`playback_error`/`analysis_progress`/`analysis_status`/`analysis_done`/`characters_updated`/`chapters_changed`/`settings_changed`）。
- `openEventStream(handlers, onOpen?) -> EventSourceHandle`：事件 URL 为 `/api/events` 并附 `token` 查询参数，逐事件名注册监听（data 解析失败给 `null`），`onopen` 回调用于断线重连后的状态对齐。`fetchPlaybackSnapshot()` = `GET /playback/state`。

### `web/src/api/types.ts` — 类型契约

- 与后端对齐的类型：`Book`、`ChapterListResponse`、`ParagraphSegment{start,end,kind,speaker,speakerId}`、`Paragraph`、`ViewChunk{index,paraIndex,start,end,text,driver,voiceId,voiceParams}`、`ChapterView`、`Character`、`PlaybackSnapshot`、`PlaybackEvent`、`DriverSummary`、`VoiceInfo`、`DriverVoicesResponse`、`CacheInfo`、`AnalysisStatus`。

### `web/src/audio/engine.ts` — HTMLAudio 引擎

- `class AudioEngine(hooks: {onStarted,onEnded,onError})`：懒建单个 `HTMLAudioElement`；`playing` 事件用 `gen` 号防陈旧上报（每个音频元素只上报一次起播）；`ended` 上报结束；`error` 上报失败。`play(index, url, rate, volume)` 给 URL 附 token 并 `audio.play()`（被浏览器自动播放策略拦截时以 `onError` 上报）；`pause` / `resume` / `setRate` / `stop`（`gen++` 清任务并卸载 src）/ `setVolume`。

### `web/src/reader/model.ts` — 渲染纯模型

- `buildRuns(paragraph, active=null) -> TextRun[]`：收集分段边界与播放高亮区间 `[start,end)` 的边界，排序后按相邻边界产出覆盖全段的 run（**天然无空隙、不越界**），并按中点判定所属分段与是否落在高亮区间内。
- `dialogueSpanIndexOf(paragraph, offset) -> number | null`：段内对白序号（与 DB `span_index` 一致），用于右键定位；`speakerAt(paragraph, offset) -> string | null`。

### `web/src/stores/`

- `player.ts`：镜像服务端快照；`applyEvent(event, data)` 是播放类事件的唯一入口（`play` 事件驱动 `AudioEngine.play`，`state_changed`/`stop`/`playback_finished` 停引擎，`pause`/`resume` 控制引擎）；动作 `load/play/pause/stop/next/prev/seek/setSpeed/setVolume` 全部 POST 到服务端，再由回推事件更新本地态；ack 三个动作 `ackStarted` / `ackEnded` / `ackAudioError` 由引擎钩子回注；`onReconnected()` 在 SSE 重连后拉快照对齐。`ready` 事件未在此处理。
- `book.ts`：`loadBooks` / `importBook`（FormData 上传）/ `removeBook` / `openBook`（拉章节列表 + 定位到上次章节 + 拉角色）/ `selectChapter`（`reloadEvenIfSame` 强制刷新）/ `loadCharacters` / `updateCharacterVoice` / `assignSegmentSpeaker`（写完后刷新角色与当前章）/ `savePosition`。
- `analysis.ts`：`start` / `reanalyze` / `cancel` / `refresh`；`beginPolling(intervalMs=1200)` 轮询状态，`onStatusEvent` 在非 running 时停止轮询。
- `settings.ts`：`load`（过滤 `has_*` 布尔键）、`save`、`loadVoices` / `driverVoices` / `testLlm` / `cacheInfo` / `clearCache`。

### `web/src/components/`

- `Bookshelf.vue`：网格卡片列表 + 隐藏的 file input 导入 + 删除按钮，打开书籍前先 `openBook`。
- `ChapterList.vue`：左栏列表，单击 `select`、双击 `dbl`。
- `ReaderView.vue`：按 `buildRuns` 渲染每个段落（跳过 `paraIndex === 0` 的标题段），点击 run 定位所在 chunk 发 `seek-chunk`；右键菜单模仿 Qt（对白段给「角色：X」+「指定角色…」，恒给「重新分析此处」）；播放中当前段用 rAF + `scrollIntoView({block:'nearest'})` 自动滚动。
- `ControlBar.vue`：unicode 字形与 Qt 版本一致（⏮ ▶ ⏸ ⏹ ⏭），速度滑杆播放中禁用，状态区显示「合成中…」/ 错误 / 「第 N 句 / 总句数」。
- `CharacterPanel.vue`：右栏角色概览（名字、`role_type`、`voice_id`），排序复用 `characters.ts::sortCharacters`（镜像 Python 的 `sort_characters` 语义）。
- `SpeakerAssignDialog.vue`：遮罩对话框，选既有角色 / 输入新角色名 / 清除归属，`confirm` 事件携带 `{mode, characterId?, name?}`。
- `Splitter.vue`：三栏可拖拽分栏，宽度存 `localStorage`（`xmod.split.<key>.left/right`），复刻 `QSplitter` 体验。

### `web/src/views/ReaderPage.vue` — 阅读页

- 三栏（章节目录 | 阅读区 | 角色面板），控制条由 `App.vue` 承载；单击章节 = 停播 + 记录位置 + 加载视图；双击 = 加载并开播（进度由 ack 持久化）；正文点击 `seek`；右键「重新分析此处」把该段**全部对白**的 `segment_id` 提交给 `analysis.reanalyze`；「指定角色…」打开对话框并调 `assignSegmentSpeaker`；返回书架前停播并写位置。`currentSpeakerFor()` 目前恒定返回 `null`（对话框不预设当前角色，代码注释标注为简化）。

### `web/src/App.vue` — 应用外壳

- 单一 SSE 连接在这里建立并把事件分发到 `player.applyEvent` / `analysis.onStatusEvent`；`characters_updated` 与 `chapters_changed` 触发角色/当前章刷新；重连回调里 `player.onReconnected()` + `analysis.refresh()`。视图在「书架」与「阅读页」之间切换。

## 13. 端到端数据流

### 桌面端一条链路

```mermaid
sequenceDiagram
    participant U as 用户
    participant MW as MainWindow
    participant TP as text_processor
    participant SVC as AnalysisService
    participant PIPE as analysis_pipeline
    participant DB as CharacterStore + AnalysisRepository
    participant SB as segment_builder
    participant CQ as ChunkQueue(QThread)
    participant CM as CacheManager
    participant DR as TTSDriver
    participant PC as PlaybackController
    participant RV as ReaderView

    U->>MW: 导入 txt（文件对话框 → books/<uuid>.txt）
    MW->>DB: add_book
    U->>MW: 双击书架打开书籍
    MW->>TP: encoding.load → chapter.split → 段长≥5 才 extract_spans
    MW->>MW: 逐章缓存分段 + 重建展示文本（偏移含段间 \n）
    MW->>DB: get_voice_map / get_position / get_characters
    U->>MW: 角色 → 分析角色
    MW->>SVC: CharacterAnalysisWorker → analyze_book(progress_cb, cancel_event)
    SVC->>PIPE: build_chunks → run_chunk（analyzer → resolution → validator → state/KB）
    PIPE->>DB: segments 归属 / scenes / analysis_results / narrative_states / memory_items
    MW->>DB: upsert_character_profile + update_character_voice + save_voice_map
    U->>MW: 双击章节播放
    MW->>SB: build(段落分段, voice_map, char_offset) → _attach_chunk_voice_meta
    MW->>PC: load_chapter + play
    PC->>CQ: 预载当前句起 6 句窗口
    CQ->>CM: get_or_synthesize(键含 driver/voice_params/speed)
    CM->>DR: driver.synthesize → mp3/wav
    CQ-->>PC: chunk_ready（置 ready_event）
    PC->>RV: chunk_changed → 黄色高亮当前句
    PC->>U: USEREVENT+1 推动逐句播放至章尾
```

### Web 端一条链路（含 SSE 事件与 ack 回环）

```mermaid
sequenceDiagram
    participant U as 浏览器
    participant API as FastAPI 端点
    participant RDS as ReaderService
    participant SESS as PlaybackSession
    participant PRE as tts_engine.preloader
    participant HUB as SSE hub
    participant ENG as AudioEngine(HTMLAudio)

    U->>API: GET /api/books/{id}/chapters/{ch}
    API->>RDS: build_chapter_view（段内相对坐标 + speaker 富化 + chunks 音色）
    RDS-->>API: 章节视图 JSON
    U->>API: POST /api/playback/load {bookId, chapterIndex}
    API->>SESS: load_chapter（窗口内已有则跳过重建）
    U->>API: POST /api/playback/play
    SESS->>PRE: synthesize_range(起点, inter_chunk_sleep=0)
    PRE->>PRE: 每次实际合成后 enforce_size_limit()
    SESS->>HUB: publish chunk_changed / progress_updated / play{url,rate}
    HUB-->>U: SSE event: play
    U->>ENG: audio.play(url?token=...)
    ENG->>API: POST /api/playback/ack/chunk-started
    API->>SESS: ack_chunk_started → 写播放进度 + progress_updated
    ENG->>API: POST /api/playback/ack/chunk-ended
    API->>SESS: ack_chunk_ended → _begin_chunk(下一句) 或 playback_finished
    Note over SESS,HUB: 未就绪时 emit buffering，chunk 就绪后回调自动起播
    ENG->>API: POST /api/playback/ack/audio-error（浏览器播放失败）
    API->>SESS: ack_audio_error → playback_error 并停播
    U->>API: GET /api/playback/state（SSE 重连后对齐快照）
```

## 14. 数据库表清单

V1 表由 `CharacterStore.init_db()` 建立：

| 表 | 字段要点 |
|---|---|
| `books` | `id TEXT PRIMARY KEY`, `title`, `filepath`, `position TEXT DEFAULT '0,0'`（"章,句"）, `created_at`；迁移新增 `current_analysis_version_id` |
| `characters` | `id INTEGER PK AUTOINCREMENT`, `book_id`, `name`, `gender`, `age_group`, `personality`（JSON 文本）, `role_type`, `speaking_style`, `summary`, `voice_id`, `profile_json`, `created_at`；迁移新增 `driver`、`voice_params`、`canonical_name`、`first_seen`、`last_seen`、`appearance_count`、`status`（默认 `active`）、`pinned`（默认 0） |
| `voice_map` | `(book_id, speaker_name)` 复合主键，`voice_id`, 迁移新增 `driver`、`voice_params`、`character_id`（子查询回填） |
| `settings` | `key TEXT PRIMARY KEY`, `value TEXT DEFAULT ''`；密钥键不入此表 |

V2 表由 `storage/migrations.py` 建立（`CREATE TABLE IF NOT EXISTS`）：

| 表 | 字段要点 |
|---|---|
| `chapters` | `id`, `book_id`, `chapter_index`, `title`, `start_offset`, `end_offset`（相对全书文本）, `content_hash`(sha1), `created_at` |
| `segments` | `id`, `chapter_id`, `segment_index`, `type`（`dialogue`/`narration`）, `text`, `start_offset`, `end_offset`（相对段落）, `global_start`, `global_end`（相对全书）, `para_index`, `span_index`（段内对白序号，旁白 -1）, `speaker_id`, `scene_id`, `speaker_source`（v2 迁移加入，`'manual'` 表示人工指定） |
| `scenes` | `id`, `book_id`, `chapter_id`, `scene_index`, `start_offset`, `end_offset`, `location`, `time_context`, `summary`, `current_event`, `emotional_context`, `confidence` |
| `character_aliases` | `id`, `character_id`, `alias`, `alias_type`（默认 `nickname`）, `confidence`, `source` |
| `character_states` | `id`, `character_id`, `scene_id`, `state_type`, `state_value`, `source_segment_id`, `created_at` |
| `relationships` | `id`, `book_id`, `character_a`, `character_b`, `relationship_type`, `status`, `confidence`, `source_segment_id`, `updated_at` |
| `narrative_states` | `id`, `book_id`, `chunk_id`, `current_scene_id`, `summary`, `state_json`, `created_at` |
| `analysis_results` | `id`, `book_id`, `chunk_id`, `analysis_version_id`, `result_json`, `status`（`ok`/`low_confidence`/`failed`）, `confidence`, `created_at` |
| `processing_history` | `id`, `book_id`, `chunk_id`, `stage`（`analyze`/`resolve`/`validate`）, `status`, `started_at`, `finished_at`, `error_message` |
| `memory_items` | `id`, `book_id`, `item_type`（`fact`/`event`/`character`/`relationship`）, `entity_id`, `content`, `priority`, `last_used_chunk`, `status`（`active`/`cold`） |
| `scene_characters` | `id`, `scene_id`→`scenes.id`, `character_id`→`characters.id`（可空，未解析的称呼保持 NULL）, `name`（LLM 原始称呼）, `source`（默认 `llm`） |
| `analysis_versions` | `id`, `book_id`, `version_name`, `model_name`, `prompt_version`, `analyzer_version`, `created_at`, `status`（默认 `running`） |

索引：`idx_chapters_book`、`idx_segments_chapter`、`idx_segments_speaker`、`idx_scenes_book`、`idx_results_book_chunk`、`idx_history_book_chunk`、`idx_aliases_char`、`idx_scene_characters_scene`。

迁移机制：`PRAGMA user_version`。`< 1` 建全部 V2 表 + `books`/`characters`/`voice_map` 的新列并置 1；`< 2` 给 `segments` 补 `speaker_source` 并置 2；`< 3` 建 `scene_characters` 并置 3。全部操作幂等（新表 `IF NOT EXISTS`，新列按 `PRAGMA table_info` 守卫），旧库只需启动一次即自动升级。

## 15. 关键不变量与设计约定

1. **偏移坐标系有三层，混用必然错位**
   - 全书坐标 `global_start` / `global_end`：各章 `content` 以 `"\n\n"` 连接（`sync_book_structure` 里章间留 2 个字符）形成单一线性文本；只有 `chapters.start_offset/end_offset` 与 `segments.global_start/global_end` 用它。
   - 段内坐标 `start_offset` / `end_offset`（`segments` 表）与 `DialogueSegment.start/end`：相对所在段落，是 `extract_spans` 的天然产物。
   - chunk 内坐标：只在生成提示词/标记时临时使用（`pipeline._chunk_paragraphs` 相对 `chunk.global_start`），不落库。
   - Web 章节视图的 `segments.start/end` 与 `chunks.start/end` 都是**段内相对**；桌面端展示文本的偏移是**当前章内相对**。两套前端坐标不同源，改动一侧必须同步另一侧（黄金 JSON 是它们的共同锚点）。
2. **`"\n\n"` 口径**：`chunk_builder` 的窗口累积、`_extend_for_min_size` 的 `_chunk_len` 与 `_make_chunk` 的正文拼接共用「段落文本 + 段间 2 字符」；`sync_book_structure` 的章间游标、段落定位游标同样是 `+2`。反之，桌面端展示文本与 `segment_builder` 用段落间 `\n`（1 个字符），所以两种口径各自内部自洽，跨体系比较长度会不一致。
3. **`segment_id` 格式与 `span_index`**：`segment_id = f"ch{chapter_index}:p{para_index}:s{span_index}"`（`pipeline._segment_id`），`span_index` 是**段内对白序号**（从 0 起，只数对白段），旁白记 `-1`。为什么不是全局对白序号：它必须能在不读全文的情况下从 `(chapter_index, para_index, span_index)` 三列直接 `SELECT` 回来（`resolve_segment` 就是这么做的），且重解析后仍稳定。前端构造 `segment_id` 时也用同一套「只数对白」的计数（`web/src/reader/model.ts::dialogueSpanIndexOf`、`ReaderPage.vue::dialogueSegmentIdsOf`）。
4. **人工归属不被覆盖**：`segments.speaker_source == 'manual'` 的行在三处受保护——`clear_segment_attribution_for_range` 的 SQL 排除、`pipeline.run_chunk` 逐条跳过、`_manual_attributions` 注入提示词并在系统提示中要求 LLM 保持。重解析（`sync_book_structure`）也用 `(chapter_index, para_index, span_index, text)` 四元键把这些列回填回去。
5. **缓存键构成**：`md5(f"{driver_id}|{voice}|{json(voice_params, sort_keys=True)}|{text}|{speed:.1f}")`，落盘为 `<key>.<file_ext>`，并接受同键 `.wav` 兄弟文件。`speed` 目前只影响键与播放速率，不改变合成音高。
6. **memory 冷热分层与唤醒**：`memory_items.status` 与 `characters.status/last_seen/pinned` 共同表达分层；`retrieve` 按「pinned 常驻 → 文本实体命中唤醒 → 活跃事实/事件 → 相关关系」拼注入行（上限 12 行）；`after_chunk` 把落后 `wake_window`（默认 5 个 chunk）的非 pinned 角色标为 `cold`，**只标记不删除**。
7. **chunk 是分析单位，不是播放单位**：`AnalysisChunk`（几千字、产生 LLM 结果）与 `ChunkInfo`/`SessionChunk`（一句或一小段、产生一个音频文件）同名不同物，`chunk.chunk_id` 形如 `<book_id>:c<sequence>`，而播放 chunk 的标识是同章内递增的整数 `index`。
8. **状态有界**：`NarrativeState` 的每个列表字段都有滚动上限（活跃角色 20、最近对白 10、重大事件 8、关系更新 8、重要事实 20），Context 另有 2000 token 预算裁剪——prompt 大小不会随书增长。
9. **分析结果三档只影响续跑策略**：`ok` / `low_confidence` 都算「已完成」（`get_done_chunks`），只有 `failed` 会在下次全量分析时重跑；低置信度结果保留在库中供局部重分析定向处理。
10. **Web 服务端是决策器，不是播放器**：`PlaybackSession` 只决定「放哪一句、什么时候请客户端放」，真实播放与结束时刻由浏览器回注 ack；因此服务端的 `chunk_index` 推进完全依赖 ack，客户端不发 ack 就会停在 `buffering`。

## 16. Studio：语音合成编辑器（M1/M2）

> 独立于书籍/分析/播放链路的新模块；schema 13 的 `studio_*` 五表（M1 建表，M2 在 `studio_roles`/`studio_lines` 增补 `source`/`role_source` 列并回填），不触碰既有表与 SSE 契约。

- 目录：`src/studio/`
  - `params.py` — 句级参数模型（`StudioEmotion`/`StudioInlineTag`/`StudioLineParams`，同时是契约 DTO 来源；含 `rateMode=atempo|instruction`，默认 `atempo`）、归一化、MiMo 文本构造（`build_style_instruction`/`build_assistant_text`/`build_user_content`；语速按 `rateMode` 决定是否写入指令）、`effective_rate_mode`（voicedesign 恒回退 `atempo`）、缓存指纹（`build_cache_fingerprint`；rate≠1 时含生效 `rateMode`）、音色绑定校验、情绪标签词表（3 组 27 个）
  - `splitter.py` — 确定性切句：段落 → `text_processor.dialogue.extract_spans(min_quote_len=1, min_span_len=1)` → 句末标点切句（>200 字先软标点再硬切）；引号/标点残片不成行；`plan_split` 重切复用（同文本复用旧行；未匹配的锁定行移到末尾）
  - `labeler.py`（M2）— `StudioLabeler`：复用 `analysis_pipeline.analyzer.make_llm_caller`，每批 ≤40 句，严格 JSON `[{id,role,emotion,confidence}]`；角色按名称/别名归一，未知角色自动创建（`source=llm`）；情绪词清洗（≤3×16 字、去重）；锁定行跳过、`role_source=manual` 行角色不改、旁白行不改角色；全部批次校验通过后单事务落库（失败 502 不写半截）
  - `store.py` — `StudioStore(TransactionalStorage)`：五表 CRUD，复用 `storage.connection` 与同一个 SQLite 库；`studio_roles.source` / `studio_lines.role_source` 纳入字段白名单
  - `tts_client.py` — `MiMoStudioClient`（同步 httpx、非流式 WAV）：`build_payload` 三模式；仅 429/5xx/超时/连接重试（指数退避），4xx 立即失败；`audio_data_uri` 样本 data URI（base64 后 ≤10MB）
  - `samples.py`（M2）— `StudioSampleManager`：MiMo voicedesign 候选试听（默认 3 个、1–5 个，试听文本 ≤200 字）；base64 上传 WAV/MP3（≤8MB、5–30 秒、ffmpeg 归一 24kHz mono s16）；候选存 `studio/voices/_candidates/<id>.{wav,json}`；选用时固化 `studio/voices/<pid>/<rid>.wav` 并返回 sha256；清理候选/项目/角色
  - `pitch_shift.py` — ffmpeg rubberband 半音偏移 + atempo 语速 + volume；`build_audio_filter(pitchSt, volumeDb, rate=1.0)`（顺序 volume→rubberband→atempo，全默认返回 None）/`wav_duration_ms`/`is_wav_bytes`；失败抛 `StudioError(code=internal)`
  - `renderer.py` — `StudioRenderer.render_line`：角色解析（`role_id=NULL` 回退旁白）→ 指纹/缓存 → MiMo → 后处理（音量/半音/rubberband + `rateMode=atempo` 时的语速 atempo；`instruction` 的语速已进指令不再改音频）→ takes/行状态；`force` 跳过缓存并写 `<key>-<nonce>.wav`（不覆盖旧 take 文件）；失败置 `failed` 并保留旧 `audio_key`
  - `exporter.py` — `StudioExporter.export_project`：缺失/过期行自动渲染（锁定缺失行报 409）→ 24kHz mono s16 拼接（含 pauseBefore/After 静音）→ WAV/MP3 → 时间轴 JSON + `studio_exports` 行；`export_file` 以 commonpath 防穿越；M2 增 `build_srt(timeline)`（SRT 字幕由导出时间轴确定性生成）
  - `service.py` — `StudioService`：项目/角色/行/规则分角/takes/批量任务（内存 OrderedDict + daemon 线程**串行**，M2 增 `cancel_job` 当前句完成后停、终态 `cancelled`）/导出/音频路径；M2 增 LLM 标注、`design-samples`/`upload-sample`/`select-sample`（固化 `voiceclone` + sha256 + 绑定行 stale）、`export_srt`、`clear_cache`；`server/deps.py::get_studio_service()` 惰性单例
  - `errors.py` — `StudioError/NotFound/Conflict/ProviderError`（code 与契约 ErrorCode 同名；端点 `_call` 转 `ContractError`）
- 表（schema 13）：`studio_projects`、`studio_roles`（M2 +`source`）、`studio_lines`（M2 +`role_source`）、`studio_takes`、`studio_exports`（DDL 见 `storage/migrations.py::_V12_TABLES`、`_migrate_v12`/`_migrate_v13`）。
- API：`src/server/endpoints/studio.py`（router 级 token 鉴权）共 29 路由（方法+路径；24 条唯一路径）：项目 CRUD/split/label、角色 CRUD/design-samples/upload-sample/select-sample、行 PATCH/render/takes/select/delete、批量 render + job 查询/取消、export + download/srt、行/take/候选样本音频、emotion-tags、缓存清理；契约组 `studio`（`src/server/contracts/models_studio.py`），新增 2 条二进制路由登记 `ROUTE_EXEMPTIONS`。
- 缓存：独立 `cache/studio/`（`CacheManager(file_ext="wav")`），键用 `CacheManager.get_cache_key`，`voice_params` 是语义指纹（不含本地路径/base64）；M2 提供 `DELETE /api/studio/cache`（返回 `removedFiles`/`freedBytes`）与首页「清理合成缓存」。样本目录 `studio/voices/`（固化石与候选分开，删除项目/角色清理候选；导出不自动删）。
- 前端：`web/src/views/StudioPage.vue` + `components/studio/{StudioRolesPanel,StudioLineList,StudioInspector}.vue` + `stores/studio.ts`（400ms 防抖、乐观 stale、批量轮询含 cancelled）+ `api/studio.ts`；导航 `#/studio`（`app/navigation.ts`）；检查器含「语速实现」下拉（atempo/instruction；voicedesign 提示回退 atempo）、半音 UI 范围 ±2（P0 听测后）、行内标签位置输入；M2 增 AI 标注按钮/结果摘要、角色试音/上传/选样/试听、批量取消渲染进度、SRT/时间轴 JSON 下载、`autoRender` 复选框与缓存清理按钮。
- P0 PoC 脚本：`scripts/studio/poc_mimo_tts.py`（真实 MiMo 调用 + 按请求/重复序号缓存 + 客观指标 + 听测样本；不入 pytest）；报告 `docs/reports/studio/P0_MIMO_POC.md`/`.json`、`docs/reports/studio/M2_IMPLEMENTATION.md`、`docs/reports/refactor/P6_03_REAL_MODEL.md`/`.json`。
- 关键不变量：
  1. 行文本为纯文本；`(风格)` 前缀与行内标签在渲染时由参数构造，原文可回显；
  2. 参数默认值不落存储、不进指纹（只影响输出的语义字段入键；voiceclone 用 `sample_hash` 不用路径）；
  3. `voicedesign` 模式只发送 `user=音色描述`，强度/指导不发送且不进指纹；语速按 `rateMode`：`atempo`（默认）走本地后处理、`instruction` 写 MiMo 指令；`voicedesign` 无法发指令恒按 `atempo`；rate≠1 时生效 `rateMode` 入指纹；
  4. 锁定行永不被规则分角/切句重排/批量渲染（含导出自动渲染）/LLM 标注覆盖；人工指定角色（`role_source=manual`）不被 LLM 覆盖；
  5. 任何失败（MiMo/ffmpeg/LLM/校验）都落到行 `failed`/`ops error` 且不落半截写入，不静默产出未处理音频；LLM 标注无部分写入；
  6. 独立于阅读器：不触碰既有 player/CacheManager/SSE 契约与表；Studio 缓存清理只清 `cache/studio` 的 wav，不碰既有阅读器缓存与导出/样本文件。
