# P5-09 交付报告：评审修复与批次收口

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-09（主责：后端/前端；依赖：P5-08）。
> 改动成形于 2026-11-26/27，收口与复验 2026-12-11。前置：P5-08 已完成正式库切换（schema 11）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 积压修复有编号、有根因、有守护测试 | 8 组根因对照（§2），新增 Python 用例 17 条、Web 用例 8 条 | 本报告 §2 每条列出位置与测试名 |
| 全量测试与生产构建通过 | Python 与 Web 双端全绿 | `pytest 630 passed, 1 skipped`（207.59s）；`vitest 23 文件 / 153 条`；`vue-tsc -b && vite build` 通过（2743 模块，3.93s） |
| 契约产物同步且不升版本 | `PlaybackStateEvent` 只增字段 | `python scripts/gen_web_contract.py --check` → exit 0，`version=1 digest=03d7d319d25bc801` |
| 未提交改动清零 | 批次 61 改 + 3 新增一次性收口；连同本报告与计划条目，提交共 66 文件（`+1860 / -787`） | `git status --short` 提交后为空 |

规模：批次本身 61 个文件修改（3 文档 / 18 源码 / 13 测试 / 27 前端）+ 3 个新增文件，`+1631 / -786`；提交含本报告与 `DEVELOPMENT_PLAN.md` 条目，共 66 文件 `+1860 / -787`。

## 2. 修复清单（按根因）

### 2.1 分析回填后播放定位必然 400

| 项 | 内容 |
|---|---|
| 旧行为 | `_apply_analysis_results` 调 `session.unload()`：服务端清空 `book_id/chunks`，前端本地快照仍 `loaded=true`，`ensurePlaybackLoaded` 判定已装载而不发 load，下一次点击定位撞空章节 → 400「chunk 越界」 |
| 现行为 | 改调 `PlaybackSession.invalidate_plan(rebuild=ReaderService.build_chapter_view, reason="analysis")`：保留书/章/句序号、按新音色重建 chunk，并广播 `playback_plan_invalidated`；重建异常只打印 traceback，不让分析发布整体失败；只影响同书会话 |
| 位置 | `src/server/analysis_jobs.py`（+54）、`src/server/playback.py` |
| 守护 | `tests/test_analysis_jobs.py::test_apply_results_rebuilds_plan_without_unloading`、`::test_apply_results_leaves_other_books_playback_alone`、`tests/server/test_playback_endpoints.py::test_analysis_result_refresh_keeps_session_usable` |
| 备注 | `invalidate_plan` 与事件本身是 P3-08 已有能力（设置/音色变更在用），本项只把分析回填这条遗漏路径接上 |

### 2.2 音频端点可读到被替换的同序号文件

| 项 | 内容 |
|---|---|
| 旧行为 | 端点先比 `session.book_id`，再调无参 `session.audio_path(index)`；重播替换文件后同一 index 可能读到旧产物，响应也没有缓存语义 |
| 现行为 | `audio_path(index, book_id=, chapter_index=, play_request_id=)` 统一校验章节与播放指令，失败抛 `LookupError` → 404（消息「播放指令已失效」/「会话章节不匹配」）；chunk URL 带 `playRequestId`；响应加 `Cache-Control: no-store` |
| 位置 | `src/server/playback.py`、`src/server/endpoints/playback.py`（+31） |
| 守护 | `tests/server/test_playback_endpoints.py::test_audio_request_cannot_read_replaced_chunk_at_same_index` |

### 2.3 定位失败把「未装载」与「真越界」混成 400

| 项 | 内容 |
|---|---|
| 旧行为 | `seek` 一律 400「chunk 越界」；服务重启或分析后前端快照过期时，用户看到的是参数错误而非「重新加载」 |
| 现行为 | 未装载/空章节 → 409「未加载章节，请先加载章节再定位」；真越界 → 400，明细带 `index` 与「本章共 N 句（0-N-1）」 |
| 位置 | `src/server/endpoints/playback.py` |
| 守护 | `tests/server/test_playback_endpoints.py::test_seek_without_loaded_chapter_conflicts`、`::test_seek_out_of_range_rejected` |

### 2.4 试听与正文播放全部无声（媒体 URL 缺契约参数）

| 项 | 内容 |
|---|---|
| 旧行为 | `<audio src>` 只带 token。`LEGACY_CLIENTS_ALLOWED=False` 自 P5-06 生效后，不带 `contract` 的媒体请求一律 409，浏览器只报「Failed to load because no supported source was found」 |
| 现行为 | `withToken()` 同时补 `token` 与 `contract`；`REFACTOR_CONTRACTS.md` 明确两类只能走查询参数的客户端（EventSource、`<audio src>`） |
| 位置 | `web/src/api/client.ts`、`docs/contracts/REFACTOR_CONTRACTS.md` |
| 守护 | `web/src/api/client.test.ts`（新增 2 条：同时带两参、空 token 不发 `undefined`） |

### 2.5 启动后浏览器不自动打开

| 项 | 内容 |
|---|---|
| 旧行为 | 就绪探测用 `url.split('?')[0] + '/api/health'`，遇到 `http://127.0.0.1:5173/?token=…` 拼出双斜杠 `//api/health`，服务端 404，探测永远失败 |
| 现行为 | `_health_url(url)` 去查询串与末尾斜杠后再拼 `/api/health`；`_probe_ready` 走它 |
| 位置 | `src/xmod_aae/cli.py` |
| 守护 | `tests/test_cli.py`（新文件，3 条） |

### 2.6 说话人归属与提示词正确性

| 项 | 内容 |
|---|---|
| 提示词 | `PROMPT_VERSION` speaker-v1.0 → **v1.1**、`ANALYZER_VERSION` 0.1 → **0.2**；`char_xxx` 与角色名一对一（`ActiveCharacter.prompt_id/prompt_label`，正文里改用 `prompt_label`）；`scenes.characters` 改回角色名；要求对每个 `segment_id` 恰好一条归属、证据不足写「未知」并降置信度，禁止代词或臆测人名 |
| 对白定位 | 对白片段按 chunk 内相对偏移取原文（`rel_start:rel_end`），不再整段回填；`AnalysisChunk.source_spans` 记录每段的（全局起点/终点/块内起点），段间空白已归一化 |
| 顺序取数 | `repository.dialogue_segments_starting_in` 与 `recent_dialogue_speakers` 按正文顺序取对白/最近说话人，替代「按 result id 取最近两块 + 解析 JSON」 |
| 冲突 | `speaker_id_conflict` / `ambiguous_alias` 判为冲突：名字置「未知」、`confidence=0`；模型给出的 `speaker_id` 作为 `preferred_id` 仅在活跃角色内生效 |
| 归属校验 | 角色/别名/场景查库都带 `book_id` 条件，杜绝跨书串数据；发布未通过时写入 `publication_error` 而不是静默丢弃 |
| 名称归一 | `_NON_ENTITY_NAMES` 增加「不详/不确定/null」；`select_canonical` 用 `dict.fromkeys` 保序去重（`set` 会打乱同长候选的相对顺序） |
| 位置 | `src/analysis_pipeline/{analyzer,pipeline,resolution,models,chunk_builder,context_builder}.py`、`src/storage/repository.py` |
| 守护 | `tests/test_candidates.py::test_assignment_validates_offered_id_and_uses_original_text`、`::test_prompt_markers_survive_normalized_paragraph_separators`、`tests/test_resolution.py::test_exact_alias_collision_uses_context_and_rejects_ties`、`tests/test_pipeline.py::test_recent_speakers_excludes_current_and_future_chunks`、`tests/test_reanalysis.py::test_reanalyze_llm_failure_does_not_blank_attribution` |

### 2.7 分析进度不可见、任务状态失真

| 项 | 内容 |
|---|---|
| 服务端进度 | 开始前回调「正在读取正文并准备分析…」；逐块上报并预取下一块信息（`_report_chunk_progress`） |
| 任务真实状态 | 摘要带 `failed/processed/reused`；全部失败时抛错而不是报完成；`phase` 由 `job.state` 改写为 `queued`（前端按 phase 判活动态）；部分完成消息改为「已发布部分分析结果，N 个文本块未通过校验…」 |
| 前端 | 新增 `AnalysisProgress.vue`；`stores/analysis.ts` 合并 SSE 与轮询快照（同 jobId 才合并、旧快照不覆盖新进度、迟到的 start 响应不重置计数），`analysisPhases.ts` 增活动/终态判定，partial 走 warning 通知 |
| 位置 | `src/services/analysis_service.py`、`src/server/analysis_jobs.py`、`web/src/{stores/analysis.ts,app/events.ts,app/analysisPhases.ts,views/TasksPage.vue,components/AnalysisProgress.vue}` |
| 守护 | `tests/test_pipeline.py::test_progress_callback_sequence`、`tests/test_analysis_jobs.py::test_partial_job_reports_unpublished_chunks`、`web/src/stores/analysis.test.ts`（4 条） |

### 2.8 MiMo 音色、缓存与 ffmpeg 转码

| 项 | 内容 |
|---|---|
| 音色设计模式 | 描述走 `user`、正文走 `assistant`，`optimize_text_preview=False`（旧值 `True` 会让 MiMo 润色正文，朗读读到的不是原文）；缓存键加 `-mimo-voicedesign-verbatim` 版本段，旧产物不再命中 |
| 内置音色 | 由 1 个（Chloe）补到 9 个：`mimo_default`、冰糖、茉莉、苏打、白桦、Mia、Chloe、Milo、Dean（来源为官方 usage-guide 链接，写进注释） |
| 前端 | 新增 `web/src/app/mimoVoice.ts`，试听与保存共用同一份 `voice_description` |
| 缓存 | 命中只刷新 atime、保留 mtime（旧实现把 atime 写到 mtime，旧文件会伪装成「刚合成」，2026-11-26 排查被误导） |
| 转码 | `wav_to_mp3` 显式 `-f mp3`：输出是原子发布临时名 `<key>.mp3.<token>.tmp`，无 `.mp3` 后缀时 ffmpeg 推断失败、静默降级留 WAV；错误日志带 exit code 与 stderr 尾部 800 字符 |
| 位置 | `src/tts_engine/drivers/mimo_driver.py`、`src/tts_engine/cache_manager.py`、`src/tts_engine/audio_converter.py`、`web/src/app/mimoVoice.ts` |
| 守护 | `tests/test_tts_drivers.py::test_mimo_sends_original_text_separately_from_voice_description`、`::test_mimo_voice_design_regenerates_audio_from_before_verbatim_mode`、`tests/test_audio_converter.py::test_wav_to_mp3_accepts_atomic_temp_output_name`、`tests/test_audio_pipeline.py::test_legacy_cache_key_still_hits` |

### 2.9 阅读器与设置页

| 项 | 内容 |
|---|---|
| 阅读定位 | `ReaderView` 的 run → chunk 换算按码点边界取段落区间；点击/右键命中改为 run 级；watch 与 `requestAnimationFrame` 在卸载时清理 |
| 章节切换 | `ReaderPage` 用 `chapterRequest` 序号丢弃迟到响应；章节视图与分析进度都绑定当前 `bookId`（不再显示上一本的视图/进度）；窄屏三栏切换（目录/正文/角色） |
| 播放控件 | `ControlBar` 接管与播放按钮状态收敛；`player` store 跟随 SSE 章节身份；`Splitter` 指针事件与卸载清理 |
| 设置与角色 | `SettingsPage` 数字输入值可保存、校验分支补齐；`CharacterEditDialog` 音色描述读写与试听；`AppNav`/`Bookshelf` 窄屏版式 |
| 守护 | `ReaderView.test.ts`、`ReaderPage.test.ts`、`CharacterEditDialog.test.ts`、`stores/player.test.ts`、`SettingsPage.test.ts` 合计新增 8 条用例 |

## 3. 契约与版本

- `PlaybackStateEvent` 新增 `bookId`、`chapterIndex`、`chapterTitle`、`chunkIndex`、`totalChunks`：**只增字段**，`CONTRACT_VERSION` 保持 1，符合 `REFACTOR_CONTRACTS.md` 的版本规则。
- 产物已重新生成并校验：`docs/contracts/schema/contract.v1.json`、`web/src/api/contract.gen.ts`。
- `LEGACY_CLIENTS_ALLOWED=False` 是 P5-06 既有代码，本项只补文档表述与前端补参，未改开关。

## 4. 验证证据（2026-12-11 复验）

| 命令 | 结果 |
|---|---|
| `.venv/Scripts/python.exe -m pytest -q` | `630 passed, 1 skipped, 1 warning in 207.59s` |
| `cd web && npm test` | `23 test files / 153 tests passed` |
| `cd web && npm run build` | `vue-tsc -b` + `vite build` 通过；2743 模块，`built in 3.93s` |
| `.venv/Scripts/python.exe scripts/gen_web_contract.py --check` | exit 0，`version=1 digest=03d7d319d25bc801` |

## 5. 未纳入 / 遗留

- 真实 LLM、Edge TTS、MiMo 在线冒烟与浏览器端到端（Playwright）未在本次执行：需要凭据与真实服务，结论仍按 P0 的 M0 规则（集成门槛单列）。
- `docs/MODULES_SUMMARY.md` 未改动：它是模块地图粒度，不含 MiMo 音色清单等实现细节，与 `MODULES.md` 无冲突。
- 本项不含性能优化与检索评测，P6-01/P6-02/P6-03 仍为「待开始」。
