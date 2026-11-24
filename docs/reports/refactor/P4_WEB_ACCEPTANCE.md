# P4 Web 功能闭环验收（P4-08）

日期：2026-11-24。范围：P4-01—P4-08 的 Web 页面、接口联调与生产构建验收。
上位计划：[开发计划](../../DEVELOPMENT_PLAN.md)；契约：[跨端契约](../../contracts/REFACTOR_CONTRACTS.md)。

## 1. 结论

- P4-01—P4-07 已完成并各自带测试；P4-08 的模拟全流程在真实 Chromium（DSH 浏览器通道）与真实 Audio 元素上走通，生产构建可用。
- 浏览器自动化脚本 `web/e2e/acceptance.spec.ts` 已就绪，但**未执行**：本机 Playwright Chromium 下载停滞（缓存目录只有 `.links`/`__dirlock`），按契约 §10 记为「未执行」，不以单测冒充浏览器结果。
- 真实外部服务仅 Ollama 连通性冒烟 pass；Edge TTS / MiMo / 云端 Chat 与真实 LLM 全量分析未执行，列入 not-run，保留到 G5-pre。
- E09/E10 属于 P5-04/P5-02·05·07，本阶段不等待其报告。

## 2. 环境与数据

| 项 | 值 |
|---|---|
| 运行环境 | Windows；Python 3.11.4（仓库 `.venv`）；Node v24.18.0；契约版本 1，schema digest `ce1e67b691f5d46a` |
| 启动方式 | `python scripts/p4/acceptance_server.py --port 8767 --token p4accept --fake-tts --fake-llm-delay 0.3`（隔离数据目录 `.tmp-p4-accept`，验收后删除） |
| 数据样本 | `web/e2e/fixtures/sample_book.txt`：3 章、重复对白（“走吧。”×2）、emoji（🎉）、短段 |
| TTS | 验收用假驱动 `fake-tts`（写真实可播放 WAV，2.0s/0.25s 两档）；真实 Edge/MiMo not-run |
| LLM | 验收用假分析服务（6 步、可取消、固定 2 角色）；真实 Ollama 仅连通性冒烟 |
| 构建 | `web/dist`（Vite 生产构建，入口 `index.html` + assets） |

## 3. 命令与结果

```powershell
.\.venv\Scripts\python.exe -m pytest -q                     # 604 passed, 211.6s
cd web; .\node_modules\.bin\vitest.cmd run                    # 22 files / 134 tests passed
cd web; .\node_modules\.bin\vue-tsc.cmd -b                   # exit 0
cd web; .\node_modules\.bin\vite build                       # dist 入口 JS 233.68 kB
.\.venv\Scripts\python.exe scripts\gen_web_contract.py --check  # 一致 digest ce1e67b691f5d46a
```

HTTP 级验收（E03）：`python scripts/p4/acceptance_flow.py`，结果：

```json
{
  "startedJobId": "5e05ba6e758b4a349db16d6cd8f27730",
  "cancellingPhase": "cancelling",
  "cancelled": "cancelled",
  "resumedJobId": "31b0d7aad6cd433899fc910aeb9f2619",
  "finalPhase": "completed",
  "resultCount": 2,
  "oldJobNotReplaced": true
}
```

## 4. 端到端矩阵（11.2）

| 编号 | 流程 | 状态 | 证据 |
|---|---|---|---|
| E01 | 空目录→配置→UTF-8/GBK 导入→全量分析→选音色→播放 | **部分通过** | 设置页改默认速度并保存（dirty 清零）；书架经 HTTP 导入后显示 `sample_book`/旧修订；任务页 UI 启动分析→已完成、本次结果数 2；阅读页真实 Chromium 播放/暂停；导入的文件选择器（GUI 弹窗）与 GBK 浏览器导入未执行 |
| E02 | 旧库副本迁移→人工记录/音色/进度核对→继续与重分析 | **部分通过（pytest）** | `tests/fixtures/migration_seed.py` + `test_revision_mapping.py`/`test_manual_overrides.py` 覆盖阅读、人工归属、音色与重分析；浏览器迁移流程与完整迁移报告留 P5-03 |
| E03 | 阻塞假 LLM→取消→冲突启动→晚到响应→继续 | **通过** | `scripts/p4/acceptance_flow.py`：cancelling→cancelled→新 job→completed；冲突启动由 P3-08/P4-04 测试与任务页 409 提示覆盖 |
| E04 | 快速 seek/切书/停止→注入旧 ready 与 ACK | **部分通过（自动化）** | P3-06 协议测试（旧 ACK/applied=false）+ P4-07 `engine.test.ts`/`player.test.ts`（旧资源回调丢弃、同一请求不重复起播）；浏览器注入未执行 |
| E05 | 刷新/断线/自动播放拒绝/第二标签页接管 | **通过（真实浏览器 + 单测）** | Chromium：重载后按快照恢复当前章/句并跟随服务端章节；`另一标签页正在控制播放`＋`接管播放` 可见，接管后状态恢复；HTTP 侧非活动客户端得到 409；拦截路径由 engine/ControlBar 单测固定 |
| E06 | 分析/预载中退出或终止进程→重启 | **通过** | 分析到 2/6 时强杀服务（taskkill）→ 重启后 `phase=interrupted`、进度 2/6、不自动重跑 → `继续分析` 新 job 到 completed |
| E07 | 章末→下一章→书末；试听；修改播放速度 | **通过（速度未浏览器复测）** | Chromium：播放自动续到第二章、第三章；试听前后状态均为 `第 3 句 / 3 句`（进度不变）；变速不改缓存键由 P3-07 测试固定 |
| E08 | 仅缓存音频、外网断开 | **部分通过** | Chromium 网络记录只有 `127.0.0.1:8767`（假 TTS 无外部依赖），播放正常；缓存命中/淘汰由 P3-07 测试覆盖；真正断外网且缺缓存时的提示未浏览器复测 |

## 5. 功能矩阵（能力 → 入口 → 后端/测试）

| 能力 | Web 入口 | 后端/契约 | 测试证据 |
|---|---|---|---|
| 首次配置与设置 | 设置页（LLM/密钥/TTS/旁白/缓存/ffmpeg） | `GET/PUT /api/settings`、`/settings/llm/test` | `SettingsPage.test.ts`、`settingsForm.test.ts`、`test_settings_service.py` |
| TXT 导入与编码/空文件 | 书架「导入书籍…」 | `POST /api/books/import`（写入前 `decode_bytes`） | `Bookshelf.test.ts`、`test_book_service.py` |
| 书架状态 | 卡片：修订/分析状态/缺文件 | `Book.analysisState` | `Bookshelf.test.ts`、`test_book_service.py` |
| 全量分析/取消/继续 | 任务页 | `/api/analysis/*` + SSE | `TasksPage.test.ts`、`analysisPhases.test.ts`、`analysis.test.ts`、E03 |
| 按章阅读/定位/来源 | 阅读页（定位框、修订徽标、人工/AI/未知样式） | `chapters`、`segment_id`、`speakerSource` | `segment.test.ts`、`ReaderView.test.ts`、`ReaderPage.test.ts`、浏览器 |
| 角色/别名/音色/试听/改名/自动配音 | 角色面板 + 编辑对话框 | `characters` 列表（aliases）、`/voice`、`/name`、`/auto-assign` | `CharacterPanel/EditDialog/book.test.ts`、`test_api_endpoints.py` |
| 人工纠错/迁移待确认 | 右键「指定角色…」+ 待确认面板（定位/指定角色） | `segments/{id}/speaker`、`/mapping-pending` | `MappingPendingPanel.test.ts`、`test_mapping_pending.py` |
| 播放/暂停/续章/恢复/接管 | 控制条 + 阅读页 | playback API/SSE、四标识 ACK | `engine/player/ControlBar.test.ts`、P3-06/P3-09 测试、浏览器 E05/E07 |
| 缓存与离线可播 | 控制条 | `/api/audio/...`、规范缓存键 | P3-07 测试、浏览器 E08 网络记录 |
| 契约与版本 | 所有请求 | `src/server/contracts` 生成链 | `test_contracts.py`（17 条） |

## 6. 未执行（not-run）与限制

1. **Playwright E2E 未执行**：`npx playwright install chromium` 长时间无产物（缓存只有锁文件），已停止并记录；脚本/配置保留，网络可用时执行 `npm run test:e2e` 即可（见 `web/e2e/README.md`）。
2. **真实 Edge TTS / MiMo / 云端 Chat**：未配置/未切换真实驱动，not-run；Ollama 连通性冒烟 pass（`{"ok":true,"message":"Ollama 连接成功"}`）。
3. **真实 LLM 全量分析**：验收分析使用假服务；真实模型只完成连通性探测，不记为分析通过。
4. **E02 迁移浏览器流程**：pytest 种子覆盖阅读/人工修正/音色；浏览器迁移与完整迁移报告留 P5-03。
5. **双标签页独立 client 的声音互斥**：服务端 409/占位与前端观察/接管 UI 已验证；受验收浏览器通道限制（同一上下文共享 localStorage/client id），未做两个独立客户端的真实出声对比，留 G5-pre 用浏览器回归补测。
6. **E09/E10**：分别属 P5-04 与 P5-02/05/07，本阶段不等待。

## 7. 验收中修正的问题

- 阅读页打开后控制条未装载播放会话（点「播放」无反应）：增加按当前书/章自动 `load`，点击正文定位前也确保已装载。
- 刷新/接管后阅读视图与播放章不一致：播放中（含暂停）让阅读页跟随服务端章节；观察端不再尝试 `load`（避免 409 抢控制）。
- 快照恢复与 SSE `play` 事件重复起播同一请求：播放器按 `playRequestId` 去重。

## 8. 结论口径

- **P4-08 完成**：模拟全流程通过、生产构建可用、每项能力有 UI 入口；未验证的真实外部服务与自动化浏览器项已单列 not-run。
- **M4**：新用户可仅用 Web 完成配置、导入、分析、阅读、纠错与播放；外部服务未验证项保留到 G5-pre，不阻塞 M4，但阻塞最终 Qt 退役。

