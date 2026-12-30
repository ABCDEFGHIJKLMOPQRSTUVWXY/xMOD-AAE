# xMOD-AAE 跨端契约草案（P0-05）

日期：2026-11-22
状态：**草案**。本文冻结「旧契约的既有语义」，并给出目标契约；不代表目标字段已经实现。
适用范围：FastAPI 后端（`src/server`）、Vue 前端（`web/src`）、桌面端（过渡期仍在用）。

读法：每节先写**当前事实**（带 file:line 证据），再写**目标约定**，最后写**验收方式**。当前事实变了要先改本文，再改代码。

---

## 0. 冻结原则

1. 本轮不改旧解析语义：章节/段落/对白的**边界**与**坐标**按现状冻结，新解析器在 P2-02 才引入新修订。
2. 新增字段必须向后兼容；**破坏性变更**要先升版本号并显式拒绝旧客户端（见 §9）。
3. 任何一端不得自行发明 ID 或坐标换算——两端都用本文的规则，且只有一处换算实现。

---

## 1. 标识符

| 名称 | 类型/格式 | 作用域 | 稳定性 | 当前实现 |
|---|---|---|---|---|
| `book_id` | 字符串（导入时生成） | 全书库 | 永久 | `books.id` |
| `revision_id` | 字符串 | 一次文本修订 | 永久；重解析产生新值 | `storage/identity.py` + revision 表（P1-02/P2-02）；P3-03 起书籍/章节 DTO 暴露 `revisionId`/`revisionKind` |
| `chapter_id` | 自增整数 | 当前库 | 仅本次导入有效 | `chapters.id`（**不得**出现在跨端 DTO；Web 用 `chapterIndex`） |
| `segment_id` | `ch{chapter_index}:p{para_index}:s{span_index}` | 全书（按章节序号定位） | 同一修订内稳定；旁白 `span_index = -1` | `analysis_pipeline/models.py:14`、`pipeline.py:460`、`storage/repository.py:325` |
| `analysis_chunk_id` | 字符串 | 一次切块计划 | 计划内唯一 | 切块器（`analysis_pipeline/chunk_builder.py`） |
| `audio_chunk_id` | 字符串 | 音频缓存 | 由缓存键推导 | 缓存文件名 = 规范键 `v2`（`v2\|driver\|voice\|params\|text` 的 md5，**不含播放速率**；P3-07 前的含速率旧键仍可命中），见 `tts_engine/cache_manager.py` |
| `play_request_id` | 目标：字符串 | 一次起播 | 唯一、不复用 | **未实现**（P3-06） |
| `session_id` / `generation` | 目标：字符串 / 单调整数 | 一次播放会话 | generation 每次切书/跳转/停止递增 | **未实现**（P3-06） |
| `attempt_id` | 目标：整数 | 一次分析尝试 | 追加，不覆盖 | **未实现**（P1-02） |

规则：

- `segment_id` 只保证在**同一 revision_id 内**稳定。重新解析改变边界时必须生成新 revision，不得让旧 ID 指向新文本。
- `chapter_id` 是物理自增值，**禁止**出现在跨端 DTO 里（现有多处仍在用，P3-01 收敛为 `chapter_index`）。
- 前端不得用数据库自增 ID 推断叙事顺序（顺序只由 `chapter_index + para_index + span_index` 或文本位置决定）。

**验收**：`tests/test_contracts.py` 固定 `docs/contracts/fixtures/*.json` 的字段集；P3-01 起用同一份 fixture 校验后端 DTO。

## 2. 坐标与编码边界

当前事实：

- 三层偏移并存：全书 `global_start/global_end`（码点）、段内 `start_offset/end_offset`、chunk 内临时偏移。
- Web 章节视图里 `segments`/`chunks` 的 `start/end` **一律是段内相对**（`web/src/api/types.ts:3-4`）。
- 后端全部按 Python 字符串索引（Unicode 码点）计算。

目标约定：

1. 后端 DTO 的坐标**只用码点**，并在字段名上标注：`globalStartCodePoint` / `segmentStartCodePoint`（过渡期保留旧名，语义不变）。
2. 换算只在前端一处实现（`web/src/reader/` 里已有 `model.ts`）：`codePointToUtf16` / `utf16ToCodePoint`。DOM `Selection`/`Range` 只接收 UTF-16 位置。
3. 测试必须覆盖：emoji（代理对）、扩展汉字（BMP 外）、CRLF、重复对白、嵌套引号。语料已在 `tests/fixtures/corpus.py`。

**验收**：现有 `tests/fixtures/golden/chapter_views.json` + `web/src/reader/model.test.ts` 已固定段内相对坐标；P4-01 已补 emoji/CRLF/代理对的往返换算用例（`model.test.ts` 19 条）。

P2-01 已落地的规范文本约定（此后新增解析都按这一套）：

1. **唯一坐标基准是规范文本**：原文去 BOM、`\r\n`/`\r` → `\n` 后的整篇文本（`text_processor/canonical.py`）。偏移一律是码点，不再用「各章 content 拼接」的伪全书坐标。
2. **可重建范围**：段落带 `span`（去首尾空白后的精确区间）与 `separator`（紧随其后的字面空白），章节另带 `lead`/`tail`，因此 `lead + Σ(text + separator) + tail == 章节原文` 恒成立；段内分段对段落精确铺满（无空隙、无重叠），拼接等于段落原文。
3. **序言不丢**：首个章节标题之前的内容是 `kind=preface` 的章节，序号顺延；无标题的整篇是单章「全文」。
4. **三类标识不混用**（`text_processor/coordinates.py`）：`SegmentRef`（修订内文本坐标）、`AnalysisChunkRef`（切块计划内文本区间）、`AudioChunkRef`（缓存键，**不是**文本坐标）。
5. **码点 ↔ UTF-16 只有两处实现**：后端 `coordinates.py`、前端 `web/src/reader/model.ts`；两侧都用 `docs/contracts/fixtures/coordinates.v1.json` 对拍（pytest 与 vitest 各一次）。交给 DOM 前必须 `codePointToUtf16`，反向用 `utf16ToCodePoint`（落在代理对中间时向下取整到整字符）。

### 2.05 阅读页定位与来源（P4-05）

- **按片段 ID 定位**：`segment_id = ch{chapterIndex}:p{paraIndex}:s{spanIndex}`，按段内第 spanIndex 个对白定位；重复对白不按文本搜索。
- **修订守卫**：片段 ID 只在同一 `revision_id` 内有效；视图 revision 变化后旧定位立即作废，不套到新正文。
- **段级来源**：`ParagraphSegment.speakerSource` 取 `manual` / `ai` / `null`；null 表示无归属（阅读页显示「低置信度/未知」）。
- **进度**：`books.position.chunkIndex` 只用于保存章的位置标记与播放恢复，切章不误标。

### 2.06 角色纠错与待确认记录（P4-06）

- **角色列表**：`Character.aliases` 只读下发；音色仍以 `characters`/`voice_map` 为准。
- **改名**：`PUT /api/books/{id}/characters/{cid}/name`，角色 ID 与音色不变；重名 409。
- **自动配音**：`POST .../characters/auto-assign` 只填空白音色，返回 `{assigned, skipped}`。
- **待确认记录**：`GET .../mapping-pending?revisionId=` 把 `revision_mapping_pending` 投影为 `MappingPendingItem`（kind/fromRef/坐标/候选/原因）；记录不隐藏，前端据此定位或人工归属。

### 2.1 修订与人工数据映射（P2-02）

- **规范修订 ID 是确定性的**：`canonical:{parser_version}:{book_id}:{规范文本指纹前 16 位}`。同一解析器 + 同一规范文本重复导入命中同一修订，不重建；解析器版本变化即得到新修订。
- **结构按修订隔离**：`revision_chapters` / `revision_paragraphs` / `revision_segments` 存规范文本的码点区间；legacy 修订仍是 `chapters`/`segments` 的现状快照，二者互不改写。`books.current_revision_id` 在 P2-02 阶段仍指向 legacy，切换是 P2-03 的显式动作。
- **映射规则**：先按 `(chapter_index, para_index, span_index)` + 文本相等判 exact；再按同段同文本判 mapped；同章同文本**不**自动映射（章内重复对白会出现多候选）。任何多候选、无候选、已被占用都写 `revision_mapping_pending`（kind = segment / override / progress），不按文本哈希合并。
- **人工数据只读**：`manual_overrides` 行不删不改；映射结论写 `manual_override_bindings(book_id, target_kind, target_id, revision_id, chapter/para/span, resolution)`，resolution 取 `exact` / `mapped` / `pending`。阅读进度写 `revision_progress`（源位置保留在 `source_position`，章内 chunk 号只保留不等价）。
- **查询入口**：`repository.list_revision_pending(book_id, revision_id?)`、`list_override_bindings(book_id, revision_id)`、`list_revision_chapters`、`get_revision_chapter`。HTTP 暴露随 P3-01/P4 的端点一起接。

### 2.2 读侧修订与按章读取（P2-03）

- **两个修订指针，含义不同**：`books.current_revision_id` 是**分析身份**（新任务、attempt、有效结果的归属）；`books.reading_revision_id` 是**读侧修订**（章节视图、标题、朗读计划）。P2-03 只切读侧，避免在 chunk plan 未按修订重建前（P2-04）把分析结果指到没有计划的修订上。
- **规范文本按修订存一份**：`revision_text(revision_id, text, char_count)`。章节视图按 `revision_paragraphs.start/end` 切片重建段落文本，服务端不再打开原 TXT；修订 ID 即缓存失效键。
- **按章查询**：`revision_chapters / revision_paragraphs / revision_segments` 都有 `(revision_id, chapter_index, ...)` 前缀索引，章节请求只取本章；禁止为此回退到全书 `segments` 扫描。
- **说话人归属**：`revision_segment_map` 记录已接受的旧坐标 → 新坐标映射（只记 `exact`/`mapped`，歧义不记）；读侧按章 JOIN 旧 `segments.speaker_id`，再用 `manual_override_bindings` 覆盖（人工优先）。
- **失败口径**：规范修订缺文本时抛 `FileNotFoundError`，**不回退**解析原文件——回退会让「按章读取已生效」的结论在坏数据上静默变成假象。

### 2.3 请求预算与切块计划（P2-04）

- **预算口径**：`总预算 = 输出预留 + 可用额度`。可用额度按「必要上下文 → 正文 → 弹性上下文」分配。`budget_tokens` 从此是**总请求预算**（默认 12000），不再是「上下文额度」；旧值 2000 只够给上下文，会让 5000 字的块永远超限。
- **必要上下文**：人工归属约束、活跃角色、当前场景、叙事状态、近期对白。它们与正文一起超预算时抛 `BudgetError`；**禁止**用「清空上下文」换通过。
- **弹性上下文**：previous 取 1/2、next 取 1/4、memory 取 1/4 的剩余额度；memory 从末端丢、previous 从头部裁、next 从尾部裁。
- **计划指纹**：`plan_config` 覆盖 model / prompt_version / analyzer_version / 三个切块尺寸 / overlap / budget / output_reserve / token_per_char / active_character_limit。`config_hash` 相同才复用同一 `chunk_plan_id`；任一变化即新计划（复用判定在 P2-06）。
- **估算与实测分开**：attempt 的 `budget_json` 里 `estimated_prompt_tokens` 是组装后的估算，`actual_usage` 只在网关真的返回 usage 时填写（云端 `usage` / Ollama `prompt_eval_count`），否则为 null。两种数字不得互相替代。

### 2.4 检索范围与来源（P2-05）

- **范围四维必填**：`RetrievalScope(book_id, revision_id, chunk_plan_id, chapter_index, chunk_sequence)`。缺任一必填字段抛 `ScopeError`；不存在「省略即全书」的兜底。
- **角色与别名按位置截断**：`characters.first_seen_chapter <= 当前章`，别名用 `COALESCE(alias.first_seen_chapter, character.first_seen_chapter)`。`pinned=1` 是用户显式决定，角色本体的位置限制例外放行（别名仍按位置）。
- **记忆与关系按来源有效性过滤**：必须 `JOIN effective_chunk_results` 且 `(revision_id, chunk_plan_id, attempt_id)` 三者与来源完全一致，同时 `source_chunk_sequence <= 当前块`。重新发布、换计划、换修订、失败未发布都会让旧来源自动失效——数据不删除，只是不再进入上下文。
- **旧知识默认不注入**：迁移 v10 之前的记忆没有 revision/plan/attempt 来源，回填不到就保持为空；这类行不参与新分析的检索。
- **高级知识抽取开关（P6-03，默认全开）**：设置 `extract_facts` / `extract_events` / `extract_relationships`（`on`/`off`）。关闭项在系统提示词末尾追加禁用指令（schema 不重排），解析层把对应字段清空、发布边界的 `_apply_writes` 再清一次；任一禁用组合都会进入计划指纹（`plan_config.extraction`），旧结果不会按旧指纹复用。默认全开时提示词与计划指纹与既往逐字一致。
- **可选向量检索（P6-02，默认关闭）**：设置 `retrieval_mode=hybrid` 且存在索引时，`memory_items_hybrid` 在**同一份已授权候选**（书/修订/计划/进度/来源有效/stale 过滤）上按 embedding 相似度把自己的前 6 条排到注入清单前面，结构化前 50 条原样保留；缺索引、`embedding_model` 不匹配或 embedding 调用失败都退回纯结构化。索引是派生 sidecar（`cache/vector/`，含 model/dim/version），换模型必须重建，删除后不影响主流程。

### 2.5 复用判定与重分析范围（P2-06）

- **复用要证明**：attempt 的 `input_fingerprint`（v2）= hash(chunk 文本, 人工修订号, revision_id, chunk_plan_id, 计划指纹)。只有「有效指针指向该 attempt」且「指纹完全相等」且「未标 stale」才复用；任何一项缺失或不等都重跑。v1 指纹（仅 chunk/文本/人工修订）与 v2 永不相等。
- **重分析范围**：`plan_reanalysis(chunks, direct_targets, propagation_cap)` 返回 (要重跑, 要标 stale, 是否截断)。直接命中块**一律重跑**（相距多远都不丢）；传播从最早命中块起最多 `propagation_cap` 块；截断点之后的非直接命中块标 stale。
- **stale 的语义**：`stale_chunk_marks(book_id, revision_id, chunk_plan_id, chunk_id)`。旧结果仍可阅读，但不再作为检索输入、也不允许按旧指纹复用；该块重新发布时标记自动删除。
- **任务完成口径**：出现 stale 或被截断 → 任务状态 `partial`（不是 `completed`），消息里给出 stale 数量；前端只认识旧 `state=done` 时由 `phase` 区分。
- **收敛（P6-01）**：`reanalyze_range(convergence=None)` 读设置 `reanalysis_convergence`（`on`/`off`，默认 `on`，设置页可切换）。每块发布后比较**下一块的模型输入指纹**（提示词 + 解析上下文 + 角色别名身份投影）；一致则余下块按旧结果复用并提前收束，且撤销本轮为传播上限打上的 stale 标记、任务不报 `partial`。判据取数异常自动退回保守传播；`off` 时行为与 P2-06 完全一致。

## 3. 分析尝试与有效结果

当前事实：

- 结果直接写 `analysis_results`，一个 `(book_id, chunk_id)` 只能有一条（`storage/repository.py:640`），重分析先 `clear_analysis_result` 再写。
- 三档状态：`ok` / `low_confidence` / `failed`；`ok` 与 `low_confidence` 都算「已完成」（`get_done_chunks`），只有 `failed` 会重跑。
- 没有 attempt 概念，历史结果无法追加保存。

目标约定：

1. **候选**（`analysis_attempts`）：每次请求一行，记录输入指纹（文本修订、配置、人工修正、上下文基线）、模型/提示词版本、候选输出、校验结论。
2. **有效结果**（`effective_chunk_results`）：每个 `(book_id, revision_id, chunk_plan_id, chunk_id)` 最多一个指针，指向一个已发布 attempt。
3. 发布必须是一个短事务：校验通过 + 事务内复核基线 + 写指针 + 更新水位，提交后才发事件。失败/取消只写 attempt 与任务结论，**不动**有效指针。
4. `low_confidence` 可以成为有效结果，但不得把不确定的新身份/关系提升为确定事实。

**验收**：P1-06 的故障注入测试（每个写入步骤抛异常都能回滚）+ P1-07 的「重分析失败仍能读旧结果」。

## 4. 人工覆盖优先级

当前事实：

- `segments.speaker_source = 'manual'` 标记人工归属（`storage/migrations.py` v2）。四处保护：清区间、重分析跳过、提示词注入、重解析回填。
- 音色写在 `characters.voice_id/driver/voice_params` 与 `voice_map`（`character_engine/character_store.py`）。

目标约定（优先级从高到低）：

1. 人工归属（`manual`）> AI 归属。
2. 人工音色 > 自动分配；「重新自动配音」必须是用户显式触发的独立操作，且只填**尚未配置**的角色。
3. 角色改名不丢音色：音色绑定 `character_id`，不绑显示名。
4. 任何写入路径都不得覆盖 source=`manual` 的行——包括未来的新发布路径。

**验收**：现有 `tests/test_manual_assign.py`；P3-04 增加「改名后音色不变」与「显式重新配音只填未配置角色」两条。

## 5. 任务状态

当前事实（`src/server/analysis_jobs.py:34`、`:93`）：

```text
state: running | done | failed | cancelled     # 只有 4 态
status() 返回：state / kind / bookId / segmentIds / current / total / message / error / resultCount
```

已知缺陷：取消接口**先**把 state 置 `cancelled`，工作线程随后才退出（`analysis_jobs.py:87`）；退出循环后仍会 `finish`。

目标状态机：

```text
queued → running → completed
                 → partial        # 达到预算上限，未覆盖全部目标
                 → failed
                 → cancelling → cancelled   # 只有工作线程真正退出才进 cancelled
进程异常退出后的非终态 → interrupted → 用户「继续」重新排队
```

规则：

- 取消只进 `cancelling`；LLM 返回后、每块提交前再查一次取消序号。
- `completed` 表示「目标范围全部达到完成条件」，不等于「每个角色都高置信度」；UI 单列待确认数量。
- 事件必须带 `job_id`；前端只接受与当前任务匹配的终态事件，迟到的旧事件丢弃。
- 服务重启不把中断任务当成功，也不默认恢复可能产生云端费用的任务。

**验收**：P1-05（`analysis_jobs.py` 状态持久化 + 恢复）+ P3-08（事件带 job_id、前端丢弃旧事件）。

## 6. 播放协议

当前事实：

- 服务端 `PlaybackSession` 是决策器，经 SSE 发事件：`play / pause / resume / stop / ready / buffering / progress_updated / chunk_changed / state_changed / playback_finished / playback_error`（`src/server/playback.py`）。
- `state_changed` 只带 `{playing, paused}`（`playback.py:435`）。
- ACK 只有 `index + message`（`src/server/endpoints/playback.py:85`），没有会话/代次/请求标识。
- 快照接口 `GET /playback/state` 是恢复依据，SSE 是通知通道。

目标约定：

1. 每条 play 指令与其 ACK 至少携带：`session_id`、`generation`、`play_request_id`、`audio_chunk_id`；线上字段名沿用现有 camelCase：`sessionId` / `generation` / `playRequestId` / `audioChunkId`。
2. ACK 与「当前待确认指令」完全匹配才接受；重复的结束 ACK 幂等；迟到 ACK 不得推进新会话。
3. `generation` 在切书、跳转、重载、停止时递增；旧 generation 的任何回调只允许复用缓存，不得触发新播放。
4. 首版单个标签页持有控制权，其他标签页只展示状态；显式接管会让旧代次失效。
5. 事件带实体 ID 与单调版本号；重连时先拉快照再丢弃旧版本事件。

**验收**：P3-06 的竞态测试——「A 书第 0 句切到 B 书第 0 句后旧 ACK 无效」「重复结束 ACK 不跳两句」。

### P3-06 落地（2026-11-22）

| 约定 | 实现 |
|---|---|
| 四标识 | `play` 事件带 `sessionId/generation/playRequestId/audioChunkId`；`audioChunkId` = P3-07 的规范缓存键 |
| 事件信封 | 带数据的播放事件多三个字段：`sessionId/generation/version`（`version` 严格递增） |
| 快照 | `GET /api/playback/state` 增加 `sessionId/generation/version/activeClientId/pendingPlayRequestId` |
| ACK 严格匹配 | `PlaybackAckBody` 可带四标识；与当前待确认指令不一致 → `applied=false`（HTTP 200），不推进正文；同票据重复结束幂等；`started` 的 index 必须落在当前章节内（否则 `invalid_index`），带票时还须等于待确认指令的 index |
| 代次递增 | `load_chapter`、`next`、`prev`、`seek`、`stop` 都开新代次并清空待确认指令 |
| 单活动标签页 | 请求头 `X-Client-Id`；首个推进控制自动认领；非活动客户端 `load/play/seek/next/prev/ack` → 409 `conflict`；`POST /api/playback/takeover` 显式接管并使旧代次失效 |
| 过渡窗口 | ACK 不带票 = 旧客户端，在 `LEGACY_CLIENTS_ALLOWED` 期间按旧语义受理（P5-06 关闭）；带票一律严格 |

枢轴测试：`tests/server/test_playback_protocol.py`（12 条，含端点级 409 与 `applied` 标志）。

### P4-07 前端接线（2026-11-24）

- 引擎回调携带完整四标识；ACK 票据来自回调本身，旧资源回调不 ACK。
- 快照恢复：播放中且有 `pendingPlayRequestId` 时按 `book/chapter/chunk` 重建 URL 与票据（`audioChunkId` 允许空）；同一请求不重复起播。
- 自动播放拦截单独提示并支持手势恢复；失败提供从当前句重试。
- 非活动标签页只观察，`observing` 期间禁用传输控制，接管后按快照重放。

### P3-09 追加（2026-11-22）

- **章末 vs 书末**：末句有效结束且还有下一章 → 先用注入的视图加载器重建下一章，
  成功后发 `chapter_finished`（null）再切换并继续播放；书末（或下一章读不到/空章）只发
  `playback_finished`。`chapters_changed` 带 `{bookId, chapterIndex}`（`chapterIndex` 可选，
  续章时给出目标章），前端可据此跟随。
- **恢复位置**：`load_chapter(start_index=..., total_chapters=...)`；端点在同章时用
  `books.position` 的 chunk 分量，越界钳制到最后一句。
- **试听**：`POST /api/audio/preview` → `{chunkId, url, format, durationMs, cached}`，
  音频走 `GET /api/audio/cache/{chunkId}`（仅接受 32 位十六进制键）。试听不装载正文、
  不认领控制权、不改阅读进度，失败只回 `provider_unavailable`，不写会话 `error`。

## 7. 错误类型

当前事实：错误以自然语言散落——`status()` 的 `error` 字符串、`playback_error` 事件的 `message`、HTTP 默认 `detail`。

目标约定：统一 `{code, message, retryable, entityId}`：

| code | HTTP | 语义 | 可重试 |
|---|---|---|---|
| `invalid_request` | 400 | 参数不合法 | 否 |
| `unauthorized` | 401 | 缺少/错误 token | 否 |
| `not_found` | 404 | 书/章节/角色不存在 | 否 |
| `conflict` | 409 | 已有任务在跑、修订已过期（stale） | 视情况 |
| `contract_mismatch` | 409 | 客户端自报契约版本与服务端不兼容（见 §11） | 否 |
| `provider_unavailable` | 502 | LLM/TTS 上游失败 | 是 |
| `provider_timeout` | 504 | 上游超时 | 是 |
| `internal` | 500 | 未分类 | 是 |
| `cancelled` | 200/SSE | 用户取消 | 否 |

`message` 面向用户，不得包含凭据、完整提示词或堆栈；堆栈只进日志。

**验收**：P3-01 冻结错误映射；P4-01 前端按 code 分流（重试按钮只对 retryable）。

## 8. 设置变更（patch 语义）

当前事实：`PUT /settings` 接收全量 `settings` 字典逐键写入；密钥键走 keyring/`secrets.json`，读取时被 `_mask()` 隐藏并附 `has_*_api_key` 布尔；写后发 `settings_changed`。

目标约定：

1. 键集合与服务端白名单校验，未知键返回 `invalid_request`（现状是静默写入）。
2. 语义改为 **patch**：只写提供的键；`null` 表示清除；密钥键只允许写，永不回读明文（只回 `has_*` 布尔）。
3. 副作用显式化：LLM 配置只对新任务生效（在跑的任务用配置快照）；TTS 驱动/音色/缓存上限变更必须触发播放计划失效（P3-08 的 `invalidate_playback_plan`）。

**验收**：P3-05 设置服务测试（白名单、patch 语义、密钥不回显、副作用触发）——
已落地为 `tests/test_settings_service.py`（13 条）与 `tests/server/test_api_endpoints.py` 的
PUT/GET 双端用例。实现要点：

- 白名单见 `services/settings_service.py::allowed_keys()`（驱动键还要在已注册驱动里）；
- 整包校验失败 → 400 `invalid_request`，**一个键都不写**；
- 凭据写入失败（系统凭据库不可用）→ 回滚本轮已写的普通设置，逐键进 `rejected`，
  不广播 `settings_changed`；
- 播放相关键（`tts_driver`/`narrator_*`）变化发布 `playback_plan_invalidated`
  `{reason, keys}`（P3-08 消费）；`default_speed` 只是播放速率，不触发重合成。

## 9. 冻结与适配期限

| 阶段 | 动作 | 判定 |
|---|---|---|
| P0（本文） | 冻结旧坐标与 `segment_id` 语义；新增字段只增不改 | 本文明细与 fixtures 入库 |
| P1-02 | 登记 legacy immutable revision/plan，旧行归属到「legacy 修订」 | 旧库升级后仍能读、能重分析 |
| P3-01 | 冻结 HTTP/SSE 契约：字段、错误、状态、版本；前端类型从同一来源生成或自动校验 | **已完成**：见 §11；破坏性变更由版本守卫拒绝旧客户端 |
| P4 | Web 页面按本文 + fixtures 开发，不再需要读后端源码 | 页面可用 fixture 独立开发 |
| P5 | 退役 Qt 与旧契约适配层 | 唯一正式版本为 Web |

## 10. 共用 fixtures 与浏览器回归

`docs/contracts/fixtures/` 是两端共用的样例数据：

| 文件 | 内容 | 现状可验证 |
|---|---|---|
| `chapter_view.v1.json` | 章节视图（段落 + 段内坐标 + chunk 音色） | 是：与 `ReaderService.build_chapter_view` 输出字段集一致 |
| `analysis_job.v1.json` | 任务状态快照 | 是：与 `AnalysisJobManager.status()` 字段集一致 |
| `playback_instruction.v1.json` | 播放指令（四标识 + 事件信封） | 是：P3-06 起由 `PlaybackPlayEvent` 校验 |
| `error.v1.json` | 错误结构 | 是：P3-01 起由 `ApiError` 校验（§11） |
| `error.conflict_stale.v1.json` | 修订已过期（409 conflict）样例 | 是：P3-01 |
| `analysis_states/*.v1.json` | 任务生命周期样例（queued/cancelling/partial/cancelled/interrupted/failed） | 是：P3-01，逐份按 `AnalysisStatus` 校验 |
| `sse_unknown_event.v1.json` | 未知 SSE 事件（前向兼容样例） | 是：P3-01，断言该事件名**不在**注册表 |
| `settings_patch.v1.json` | patch 请求/响应（applied / rejected / 遮蔽后的 settings） | 是：P3-05 起由 `SettingsBody` / `SettingsPatchResult` 校验 |

浏览器回归执行方式（P0 现状 → P4 目标）：

- 现状：`web/` 只有 Vitest 单测（1 个文件 5 条，`src/reader/model.test.ts`），无 jsdom、无 e2e。
- P4-01 起：Vitest + `@vue/test-utils`（组件层）+ 一次真实浏览器冒烟（Playwright，仅覆盖播放/暂停/切章三条主路径）。
- P4-01 落地（2026-11-24）：jsdom 组件测试已启用（Bookshelf/SettingsPage/TasksPage/StateView）；`web/playwright.config.ts` + `web/e2e/smoke.spec.ts` 已就绪，缺 `PW_BASE_URL` 或浏览器内核时整组 skip 并记录「未执行」。
- P4-08 验收（2026-11-24）：新增 `web/e2e/acceptance.spec.ts` 与 `scripts/p4/acceptance_server.py`；本机 Playwright 内核下载停滞，浏览器自动化记为 not-run，改用真实 Chromium 手工回归并在 `docs/reports/refactor/P4_WEB_ACCEPTANCE.md` 记录命令与证据。
- 不改变产品技术栈：仍是 Vue 3 + Vite + FastAPI，不引入 Electron/Tauri。
- 依赖门槛：Playwright 只在开发依赖里，CI 缺失时该用例跳过并记录「未执行」，不以单测冒充浏览器验证。

**验收**：`tests/test_contracts.py` 校验前两份 fixture 与真实 DTO 的字段集一致；草案三份只校验 JSON 合法且四标识齐全（防止 P3-06 悄悄少字段）。

---

## 11. 契约版本与生成链路（P3-01 落地）

唯一事实来源是 `src/server/contracts/`（pydantic v2 模型），链路为：

```text
src/server/contracts/*.py  ──contract_schema()──▶ docs/contracts/schema/contract.v1.json
                          ──gen_web_contract.py─▶ web/src/api/contract.gen.ts ──▶ types.ts（仅再导出）
```

- `contracts/version.py`：`CONTRACT_VERSION`（当前 1）、请求头 `X-Contract-Version`、
  SSE 查询参数 `contract`、`LEGACY_CLIENTS_ALLOWED`（过渡窗口，P5-06 后置 False）。
- `contracts/errors.py`：错误码枚举 + HTTP 状态映射 + 四个全局处理器；非 2xx 一律
  `{"code","message","retryable","entityId"}` 并附兼容键 `detail`（同 message）。
- `contracts/events.py`：`SseEventPayloads` 的字段即事件名，`EVENT_MODELS` 由其派生；
  生成到 TS 后是 `EventPayloadMap`/`EventName`，前端 `openEventStream` 按事件名绑定
  data 类型。
- `contracts/document.py`：根文档把五组 DTO（catalog/analysis/playback/settings/studio）
  与事件载荷聚成一份 schema，
  `schema_digest()` 作为产物指纹（写在 TS 头部，也由 `GET /api/contract` 回给客户端）。
- 重新生成：`python scripts/gen_web_contract.py`；只校验：`--check`（到达 redeye
  视 CI 与 `tests/test_contracts.py::test_contract_artifacts_are_current`）。

**版本协商**：客户端在每个 HTTP 请求带 `X-Contract-Version`；发不出自定义请求头的
两类客户端一律走 `?contract=`——EventSource（`/api/events`）与 `<audio src>`
（`/api/audio/...`，由 `withToken()` 统一补参）。服务端只接受与 `CONTRACT_VERSION`
相等的自报版本，否则在进入端点前返回 409 `contract_mismatch`；**不带**版本按
`LEGACY_CLIENTS_ALLOWED=False` 一律拒绝（P5-06 已关闭过渡窗口）。因此：只增字段不升版本；删字段、改语义、改事件载荷必须升版本，
旧客户端会被明确拒绝，而不是收到形状错误的数据。

**本轮冻结范围**：books/chapters/reader/characters（含请求体）、analysis 任务状态与
事件、playback 快照/控制/ack 与事件、settings/voices/cache 响应、`/api/health`、
`/api/contract`。**P3-05 已补齐**：settings 的键白名单、patch 语义与密钥 retain/set/clear（见 §8）。
**P3-06 已补齐**：播放四标识、代次/版本、ACK 票据与单活动标签页（见 §6 的落地表）。
**仍不在本轮**：播放计划失效的**消费方**（P3-08；P3-05 只发布
`playback_plan_invalidated` 意图）、按修订的书籍 DTO（P3-03）。前四份 fixture 中
`playback_instruction.v1.json` 仍是 P3-06 的目标草案，`settings_patch.v1.json` 仍是
P3-05 的目标草案。

**已知边界**：`GET /api/settings` 的响应仍是键值字典（`SettingsView` =
`Record<string, string | boolean>`）：值的集合由 settings 表内容决定，但**写入**已被
白名单约束；`PUT` 的响应是具名的 `SettingsPatchResult`。若 P4-02 需要穷举键，可按
本§把 `SettingsView` 收紧为具名模型（只增不改即可）。

**M1 增补（Studio，2026-12-28）**：新增 `contracts/models_studio.py` 与契约组
`studio`（项目/角色/行/句级参数/生成历史/任务/导出 DTO，含请求体）；句级参数
直接复用 `studio.params` 的 pydantic 模型。新增 `/api/studio/*` 22 个路由，其中
3 个二进制端点（行音频/历史 take 音频/导出下载）按阅读器音频端点同口径登记在
`tests/test_contracts.py::ROUTE_EXEMPTIONS`。**只增不改**：`CONTRACT_VERSION`
保持 1，未改任何既有端点/事件载荷；契约产物重新生成后
`schemaDigest=21dee498242a748f`（`/api/contract` 与 TS 头部同值）。
`contracts/registry.py::_endpoint_modules` 已纳入 `studio` 端点模块。

**2026-12-30 增补（P0 听测后）**：句级参数新增可选字段 `rateMode`
（`"atempo"` 默认 | `"instruction"`，`StudioLineParams` 复用为契约 DTO）；属于
**只增字段**（缺省仍为 `atempo`，旧客户端请求不变），`CONTRACT_VERSION` 保持 1；
契约产物已重新生成，`schemaDigest=7914266208645332`。

**2026-12-30 M2 增补（Studio S-12…S-16）**：契约新增 `StudioLabelBody` /
`StudioLabelFailure` / `StudioLabelResult`（LLM 标注）、`StudioSample` /
`StudioSamplesResponse` / `StudioDesignSamplesBody` / `StudioSelectSampleBody` /
`StudioUploadSampleBody`（角色试音/上传/选样）、`StudioCacheClearResult`（缓存清理）；
`StudioRole` 增可选 `source`（`user`/`llm`，默认 `user`），`StudioLine` 增可选
`roleSource`（`""`/`rule`/`manual`/`llm`，默认空串），`StudioJob.status` 增
`cancelled`，`StudioExport` 增 `srtUrl`。全部为只增字段/新模型，`CONTRACT_VERSION`
保持 1；新增 `/api/studio/*` 路由 8 条（标注、试音、上传、选样、取消任务、
清理缓存、SRT 下载、样本候选音频，其中后 2 条二进制端点加入 `ROUTE_EXEMPTIONS`）。
契约产物已重新生成，`schemaDigest=fcdd3a1663272908`。
