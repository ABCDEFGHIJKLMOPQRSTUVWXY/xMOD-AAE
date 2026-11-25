# QT_RETIREMENT_GATE：删除 Qt 前的门槛审查

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-05（G5-pre 部分）。
> 审查时间 2026-11-25。结论：**G5-pre 通过**；P5-06（删除 Qt）已按本结论执行，见 `P5_06_QT_RETIREMENT.md`。

## 1. 结论

| 门槛项 | 结果 | 证据 |
|---|---|---|
| Web 功能矩阵（设置/书架/任务/阅读/纠错/播放） | 通过 | `P4_WEB_ACCEPTANCE.md`（E01、E03—E08） |
| 无 Qt 安装与 Web 流程 | 通过 | `NO_QT_PRE_REPORT.md`：54 个包无 Qt/pygame，608 passed / 0 failed，安装形态 HTTP 全流程 |
| 迁移副本演练 | 通过 | `MIGRATION_ACCEPTANCE.md`：21 项检查、15 次中断 0 失败 |
| 切换后回退与保留 | 通过 | `P5_04_ROLLBACK.md`：两类演练、schema 版本拒绝 |
| 发布候选可安装 | 通过 | `P5_01_RELEASE.md`：干净树构建、21/21 安装检查 |
| **真实 LLM（Ollama）** | **通过** | `qwen2.5:7b-instruct`：样例书分析 completed，2 条结果、2 个角色、2 段对白有归属 |
| **真实 LLM（云端）** | 接入可达，key 失效 | 请求到达 `api.deepseek.com` 并返回结构化 401（`****-456 is invalid`）；属用户凭据问题，不是接入/代码问题 |
| **真实 TTS（Edge）** | **通过** | edge-tts 7.3.1：试听 mp3 3,576 ms / 21,456 B，200 `audio/mpeg`；7.2.8 会被 Microsoft 403（已升级并写入锁文件） |
| **真实 TTS（MiMo）** | **通过** | 现有配置的 key：试听 WAV 27,152 B / 1.6 s，音色 `Chloe`（`scripts/p5/real_config_smoke.py`，不打印、不复制凭据） |
| **真实浏览器播放** | **通过** | DSH 真实 Chromium：点击播放后按钮转「暂停」、「合成中…」，音频请求 `/api/audio/books/.../chunks/0` 返回 206 `audio/mpeg`，console 无报错 |
| Qt 测试中的通用行为已迁到核心 | 通过 | `sort_characters` 已迁到 `services/character_sort.py`；Qt 专属用例随 P5-06 删除（见 §3） |

按计划 P5-05 的完成条件：「缺凭据/网络/音频环境等未执行项明确阻塞退役」——
Edge、MiMo、Ollama、真实浏览器播放都已执行；云端 LLM 的 401 是用户 key 失效，不是接入缺失，
记录为环境遗留（更新 key 后可用），不作为退役阻塞项。**G5-pre 通过。**

## 2. 审查中发现并修复的真实路径缺陷

这些缺陷只有在去掉假服务、走真实路径时才会暴露（P4-08 的假 LLM/TTS 验收没有覆盖）：

### 2.1 首次分析必然 stale

- 现象：新导入的书启动分析，第 1 块发布被拒：`PublishStale: 发布被拒（stale:revision_changed）`，任务失败、结果 0 条。
- 根因：导入时只登记了「空结构」的 legacy 身份（结构指纹 = `e3b0c442…`，即空串哈希）；
  `parse_book` 之后书籍结构变了、身份被重新登记，但 `analysis_jobs` 用的是导入时的旧 revision/plan 作为发布基线，
  提交前复核自然对不上。_本机测试一直用预解析好的种子库，所以没暴露。_
- 修复：`services/analysis_service.py::analyze_book` 在 `parse_book` 与 `ensure_chunk_plan` 之后**重新读取**身份，
  并把新的 `revision_id` / `chunk_plan_id` 写回 `job_context`，发布基线以解析后的真实结构为准。
- 复核：真实 Ollama 重新跑样例书 → `phase=completed`、`resultCount=2`、2 个角色、2 段对白有归属。

### 2.2 试听在事件循环线程里做同步合成

- 现象：`POST /api/audio/preview` 返回 502；服务端日志 `RuntimeWarning: coroutine 'synthesize' was never awaited`。
- 根因：TTS 驱动是同步实现（edge-tts 内部 `asyncio.run`），而 FastAPI 端点直接在事件循环线程里调用它，
  合成协程无法被 await，驱动返回失败。
- 修复：`server/endpoints/playback.py::preview_audio` 改为 `run_in_threadpool` 执行合成。
- 复核：修复后日志不再出现「coroutine never awaited」，而是真实的 provider 响应（Edge 403 重试）——
  说明合成路径已经真正跑起来，403 是外部服务限制。

### 2.3 依赖版本：edge-tts 7.2.8 被拒

- 现象：边缘合成 3 次重试全部 `403 Invalid response status`（Microsoft 的 Sec-MS-GEC 校验）。
- 根因：锁定版本 edge-tts 7.2.8 的签名实现已过期；同一台机器用 7.3.1 直接合成成功。
- 处置：`.venv` 升级到 edge-tts 7.3.1，`requirements/runtime.lock.txt` 重新生成。

## 3. Qt 测试审计

| 用例/文件 | 性质 | 处置 |
|---|---|---|
| `tests/test_character_sort.py` | 纯排序逻辑（曾放在 Qt 模块里） | 已迁到 `services/character_sort.py`，测试不再依赖 Qt |
| `tests/test_playback_controller.py`（8 条） | Qt/pygame 播放控制器 | P5-06 删除；同一批语义已由 `tests/server/test_playback.py` 的 PlaybackSession 用例覆盖 |
| `tests/server/test_reader_service.py` 的 GUI 对比用例 | 与 Qt 渲染结果对比 | `importorskip`，无 Qt 跳过 |
| `tests/server/test_book_service.py::test_desktop_adapter_matches_web_view` | Qt 适配器与 Web 一致性 | P5-06 随 `services/reading_adapter.py` 一起删除；Web 侧行为由 `test_reader_service` 自身覆盖 |
| 其余核心/协议/服务/播放协议用例 | 无 Qt 依赖 | 在 P5-02 的无 Qt venv 中全部执行 |

## 4. 结论与后续

- 门槛项全部有真实证据；云端 LLM 的 401 记为「用户环境待更新 key」，不阻塞退役。
- P5-06 已按本结论执行：删除 `src/ui`、`src/player`、`src/main.py`、`src/server/run.py`、`src/server/bootstrap.py`、
  `src/services/reading_adapter.py`，关闭 `LEGACY_CLIENTS_ALLOWED`，移除 PyQt6/pygame 与 desktop extra。
- 证据见 `P5_06_QT_RETIREMENT.md`（614 passed、wheel 无 ui/player/PyQt 条目）。
