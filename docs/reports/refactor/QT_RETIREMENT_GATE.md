# QT_RETIREMENT_GATE：删除 Qt 前的门槛审查

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-05（G5-pre 部分）。
> 审查时间 2026-11-25。结论：**G5-pre 不通过，P5-06（删除 Qt）不得开始。**

## 1. 结论

| 门槛项 | 结果 | 证据 |
|---|---|---|
| Web 功能矩阵（设置/书架/任务/阅读/纠错/播放） | 通过 | `P4_WEB_ACCEPTANCE.md`（E01、E03—E08） |
| 无 Qt 安装与 Web 流程 | 通过 | `NO_QT_PRE_REPORT.md`：54 个包无 Qt/pygame，608 passed / 0 failed，安装形态 HTTP 全流程 |
| 迁移副本演练 | 通过 | `MIGRATION_ACCEPTANCE.md`：21 项检查、15 次中断 0 失败 |
| 切换后回退与保留 | 通过 | `P5_04_ROLLBACK.md`：两类演练、schema 版本拒绝 |
| 发布候选可安装 | 通过 | `P5_01_RELEASE.md`：干净树构建、21/21 安装检查 |
| **真实 LLM** | **通过** | Ollama `qwen2.5:7b-instruct`：样例书分析 completed，2 条结果、2 个角色、2 段对白有归属 |
| **真实 TTS（Edge）** | **通过** | edge-tts 7.3.1：试听 mp3 3,576 ms / 21,456 B，200 audio/mpeg；7.2.8 会被 Microsoft 403（本次一并升级） |
| **真实 TTS（MiMo）** | **未执行** | 需要用户 API key；按安全边界不读取凭据文件，无法在本轮冒烟 |
| **真实浏览器播放** | **通过** | DSH 真实 Chromium：点击播放后按钮转「暂停」、「合成中…」，音频请求 `/api/audio/books/.../chunks/0` 返回 206 `audio/mpeg`，console 无报错 |
| Qt 测试中的通用行为已迁到核心 | 通过（部分） | `sort_characters` 已迁到 `services/character_sort.py`；Qt 专属用例清单见 §3 |

按计划 P5-05 的完成条件：「缺凭据/网络/音频环境等未执行项明确阻塞退役」——
本轮还缺 MiMo 真实合成与云端 LLM 两条，因此**门槛不通过**，这与「代码准备可以做」不冲突。

## 2. 审查中发现并修复的真实路径缺陷

这两个缺陷只有在去掉假服务、走真实路径时才会暴露（P4-08 的假 LLM/TTS 验收没有覆盖）：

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

## 3. Qt 测试审计

| 用例/文件 | 性质 | 处置 |
|---|---|---|
| `tests/test_character_sort.py` | 纯排序逻辑（曾放在 Qt 模块里） | 已迁到 `services/character_sort.py`，测试不再依赖 Qt |
| `tests/test_playback_controller.py`（8 条） | Qt/pygame 播放控制器 | `importorskip`，随 P5-06 退役 |
| `tests/server/test_reader_service.py` 的 GUI 对比用例 | 与 Qt 渲染结果对比 | `importorskip`，无 Qt 跳过 |
| 其余核心/协议/服务/播放协议用例 | 无 Qt 依赖 | 在 P5-02 的无 Qt venv 中全部执行 |

## 4. 阻塞退役的具体条件

1. **MiMo TTS**：需要用户提供 key 并授权一次真实合成冒烟（Edge 已通过）。
   MiMo 是仍在保留的另一个 TTS 驱动。
2. **云端 LLM**：需要用户提供 key 并授权一次真实 chat 冒烟（本地 Ollama 已通过）。
   云端与本地 Ollama 是两套驱动，按计划需要分别冒烟。

在以上两项补齐之前：**不删除 Qt、不关闭 `LEGACY_CLIENTS_ALLOWED`、不执行 P5-06**。

## 5. 未执行清单

- 真实 MiMo TTS 合成（缺 key，未读取凭据）。
- （已解决）Edge TTS 合成：7.2.8 被 403，升级 7.3.1 后通过并写入锁文件。
- （已解决）真实 Chromium 播放：用 DSH 浏览器完成（Playwright 内核下载停滞，改用宿主 Chromium）。
- 真实云端 LLM（只用本地 Ollama；云端需要用户 key）。
