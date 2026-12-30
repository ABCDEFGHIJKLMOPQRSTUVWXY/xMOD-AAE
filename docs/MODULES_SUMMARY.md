# xMOD-AAE 模块摘要
> 逐模块签名、数据表、端到端数据流与关键不变量见 `docs/MODULES.md`（权威）；本文只做索引与状态速览。
## 项目定位
把中文 txt 小说变成按角色分音色、逐句播放的有声书：文本结构化 → V2 分析（切块/上下文/LLM 归属/角色解析/校验/状态/记忆）→ 角色→音色 → TTS 合成与缓存 → 桌面端（PyQt6 + pygame）或 Web 端（FastAPI + Vue3）播放。

## 分层结构
| 层 | 目录 | 一句话职责 |
|---|---|---|
| 基础设施 | `src/`：`main.py` `config.py` `secret_store.py` | 桌面端入口；`%APPDATA%/xMOD-AAE` 路径与 V2 默认参数；密钥走 keyring/文件 |
| 文本与分析 | `src/text_processor/` `src/services/` `src/analysis_pipeline/`（11 模块） | 编码/章节/分段；应用服务（解析落库、全量分析、局部重分析）；切块、规则场景、上下文预算、LLM 分析、角色解析、五级校验、叙事状态、记忆、版本、编排 |
| 存储与角色 | `src/storage/` `src/character_engine/` | `AnalysisRepository`（V2 表）+ `user_version` 幂等迁移；V1 表读写、LLM 底层调用、角色→音色、音色描述 |
| 语音合成 | `src/tts_engine/` | 合成单元构建、缓存键与淘汰、共享预载循环、drivers（edge-tts / mimo） |
| 配音工作台（Studio，M1/M2） | `src/studio/`、`src/server/endpoints/studio.py`、`web/src/views/StudioPage.vue` | 独立剧本项目：确定性切句/规则分角或 LLM 标注 → 句级参数（情绪/音高偏移/语速/音量/停顿/行内标签）→ MiMo 云端逐句合成（缓存/takes/force）→ 本地 ffmpeg rubberband 半音偏移/atempo → 试音/上传样本固化 voiceclone → 拼接导出 MP3/WAV + 时间轴/SRT；批量取消与缓存清理；schema 13 的 `studio_*` 五表 |
| 桌面端 | `src/player/` `src/ui/`（8 文件） | Qt 播放状态机、QThread 合成队列、pygame 封装；主窗口编排、书架、章节目录、阅读区、控制条、角色面板、设置、指定角色 |
| Web 端 | `src/server/` `web/src/` | FastAPI 应用、SSE hub、章节视图契约、无头播放会话、8 组端点；Vue3 的 HTTP/SSE 接入、HTMLAudio 引擎、渲染模型、Pinia stores 与组件 |

## 核心要点
1. **两套前端共用一个核心**：桌面端直接调用，Web 端经 `src/server`；`storage` / `analysis_pipeline` / `tts_engine` / 数据库与缓存目录都是同一份。
2. **偏移坐标不可混用**：全书 `global_*`、段内 `start_offset/end_offset`、chunk 内临时偏移三层；Web 章节视图的 segment/chunk 一律段内相对，桌面端展示文本偏移是章内相对，黄金 JSON 是共同锚点。
3. **`segment_id = ch{chapter}:p{para}:s{span}`，`span_index` 是段内对白序号**（旁白 -1），因此能只靠三列 `SELECT` 换回段行。
4. **人工归属受保护**：`segments.speaker_source = 'manual'` 在清区间、重分析跳过、提示词注入（要求 LLM 保持）、重解析回填四处都不被覆盖。
5. **缓存键 = md5(driver_id / voice / json(voice_params) / text / speed)**，切引擎或改 voicedesign 描述不会复用旧音频；`.wav` 是同键降级兄弟文件。
6. **记忆是冷热分层 + 名字命中唤醒**：`pinned` 常驻、文本子串命中唤醒、`wake_window` 外置 `cold`（只标记不删除）；状态字段与上下文预算都有上限。
7. **分析结果三档**：`ok` / `low_confidence` 都算完成（`get_done_chunks`），只有 `failed` 会全量重跑；低置信度留给局部重分析。
8. **Web 服务端只做决策**：`PlaybackSession` 决定放哪句与何时请客户端播放，真实播放与结束由浏览器回注 ack 驱动推进。

## V2 分析流水线阶段状态（Phase 1-10）
| Phase | 内容 | 落地程度（依据源码） |
|---|---|---|
| 1 | 数据模型 | 已落地。`models.py` 九个 dataclass + `migrations.py` 的 11 张 V2 表；注意 `AnalysisChunk.scene_ids` 存的是场景序号而非 `scenes.id` |
| 2 | Semantic Chunk Builder | 已落地。按章节/场景/对白转换/段落优先级切分，`target/min/max` 与 overlap 生效（min 由 `_extend_for_min_size` 落实，长度含段间 `\n\n`）；场景边界是**纯正则** `scene_detector` |
| 3 | Context Builder | 已落地。`ContextBuilder` 组装 previous/next/active_characters/scene/state/memory/recent_dialogue，按 2000 token 预算分级裁剪 |
| 4 | Speaker Attribution | 已落地。`build_marked_text` 注入【对话N】、`Analyzer` 产出 speaker_id+confidence，替换了 V1 的批式 `identify_speakers` |
| 5 | Character Resolution | 已落地。alias/称呼精确与后缀匹配、场景与最近说话人打分、代词兜底、canonical 提升、alias 冲突检测；不确定则不建角色 |
| 6 | Validation | 已落地。五级校验（结构/对白覆盖/角色/ID 稳定/State 基础版），三档定级写入 `analysis_results.status` |
| 7 | Narrative State | 已落地。每 chunk 更新并落 `narrative_states`，同时写 `memory_items` / `relationships` / `character_states`；基础版：`scenes.current_event` / `scenes.emotional_context` 两列存在但 `pipeline._parse_result` 不赋值（恒为空），LLM 输出 schema 也未声明这两个字段 |
| 8 | Memory Compression / Retrieval | 基础版。Active/Cold 分层 + `pinned` 常驻 + 唤醒可行，但检索是**名字/别名子串命中**，无向量或语义检索 |
| 9 | 局部重新分析 | 已落地。`reanalyze_range` 支持按 segment/章节定位，并按 `_propagate_targets` 向后传播（默认上限 200 chunk），前置状态按 chunk `sequence` 严格取前文 |
| 10 | Analysis Version | 已落地。`VersionManager` 记录 model/prompt/analyzer 版本并设为 `books.current_analysis_version_id`，`compare()` 可按 chunk 对比说话人变化 |

未实现/未接线（源码可见）：场景落库行的区间取整个 chunk、摘要由 LLM 输出；`scene_detector` 的低置信度标记注释说「可供后续场景表使用」，实际没有消费点；场景在场角色已落 `scene_characters`（schema v3）并回填 `character_id`，但目前只用于缩小称呼解析的候选范围，不参与切分。
