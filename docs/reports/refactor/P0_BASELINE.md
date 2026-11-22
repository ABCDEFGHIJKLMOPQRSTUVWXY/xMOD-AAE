# P0 基线与隔离报告（P0-01 / P0-02 / P0-03 部分）

> 生成：2026-11-22 02:27（Asia/Shanghai）。环境：Windows 10 / DSH bash，仓库 `D:\Github\xMOD-AAE`。
> 本文只记录可复核的事实与被测过的路径；未执行的项目单列在 §7，不用历史 README 的数字代替本轮结果。

## 1. 代码状态

| 项 | 值 | 证据 |
|---|---|---|
| 分支 / HEAD | `main` / `99e8120`（`v1`） | `git rev-parse --abbrev-ref HEAD`、`git rev-parse --short HEAD` |
| 工作树 | 69 项：31 修改、3 删除、35 未跟踪（含本轮新增） | `git status --porcelain` |
| 删除（既有改动，非本轮） | `src/character_engine/aggregator.py`、`src/character_engine/speaker_normalizer.py`、`tests/test_speaker_normalizer.py` | 同上 |
| 既有新增包（未跟踪） | `src/analysis_pipeline/`、`src/server/`、`src/services/`、`src/storage/`、`tests/server/`、`web/` 等 | 同上 |

本轮新增文件（未提交）：

- `src/config.py`：新增 `DATA_DIR_ENV = "XMOD_AAE_DATA_DIR"` 数据目录注入点（P0-02）。
- `tests/conftest.py`：新增 4 个 autouse 隔离 fixture 与替身/语料 fixture（P0-02）。
- `tests/fixtures/doubles.py`：`FakeLLM`、`FakeTTSDriver`、`FakeKeyring`、`wav_bytes()`。
- `tests/fixtures/corpus.py`：编码/短对白/重复句/emoji/后文具名语料 + 百万字合成样本。
- `tests/test_p0_isolation.py`：13 条隔离自检。
- `tests/README.md`：测试模式与隔离契约说明。
- `scripts/p0/measure_reader.py` + `docs/reports/refactor/P0_READER_BASELINE.json`：章节读取基线（P0-03）。

本轮未覆盖、未回退任何既有工作区改动。

## 2. 解释器与依赖

```text
.venv\Scripts\python.exe -V   -> Python 3.11.4
node -v / npm -v               -> v24.18.0 / 11.17.0
```

| 依赖 | 实际版本 | 依赖 | 实际版本 |
|---|---|---|---|
| fastapi | 0.141.1 | pytest | 9.1.1 |
| starlette | 1.6.0 | PyQt6 | 6.11.0 |
| uvicorn | 0.52.4 | pygame | 2.6.1 |
| httpx | 0.28.1 | edge-tts | 7.2.8 |
| pydantic | 2.13.5 | mutagen | 1.48.1 |
| python-multipart | 0.0.32 | chardet | 7.4.3 |

`requirements.txt` 只有下限（`>=`），实际安装版本以上表为准；本轮没有升级或锁定任何依赖。

## 3. 入口与数据范围

| 形态 | 启动 | 说明 |
|---|---|---|
| 桌面 | `python src/main.py` | 隐式 `sys.path` 含 `src/`；PyQt6 MainWindow + pygame mixer |
| Web | `python -m src.server.run` | `--port`（0=随机）、`--no-browser`、`--token`；`server/bootstrap.ensure_paths()` 注入仓库根与 `src/`；就绪探测 `/api/health` 后开浏览器 |

**数据根**（`src/config.py`）：`%APPDATA%\xMOD-AAE` → `books/`、`cache/`、`store.db`（WAL）、`secrets.json`（keyring 不可用时的回落文件）。
本轮新增 `XMOD_AAE_DATA_DIR` 覆盖：设置后全部数据路径改到该根目录（测试、隔离实例、迁移演练都用它）。

当前真实数据目录（只读列出，未读取内容）：

| 文件 | 大小 | 时间 |
|---|---|---|
| `store.db` | 1,302,528 B | 2026-09-25 22:41 |
| `store.db-shm` | 32,768 B | 2026-11-17 16:55 |
| `store.db-wal` | 0 B | 2026-11-17 16:54 |
| `secrets.json` | 109 B | 2026-09-21 13:02（未打开） |

WAL 存在：P0-04 的一致性备份不能用「复制 `store.db`」实现，必须走 SQLite 备份 API 或 checkpoint。

## 4. 桌面 / Web 功能对照

| 能力 | 桌面 | Web | 证据 |
|---|---|---|---|
| 书架 / 导入 / 删除 | 有 | 有 | `web/src/components/Bookshelf.vue`、`stores/book.ts`（`/books`、`/books/import`、`DELETE /books/{id}`） |
| 章节列表 + 章节视图 | 有 | 有 | `stores/book.ts`（`/books/{id}/chapters`、`/books/{id}/chapters/{i}`） |
| 角色面板 / 人工改归属 | 有 | 有 | `CharacterPanel.vue`、`SpeakerAssignDialog.vue`、`POST /books/{id}/segments/{sid}/speaker` |
| 换音色 / 音色表 | 有 | **部分** | `/voices` 仅在 `stores/settings.ts` 内被调用，而无组件使用该 store |
| 分析启动 / 取消 / 重分析 | 有 | 有 | `stores/analysis.ts` + `App.vue` 轮询状态 |
| 播放控制 + ack | 有 | 有 | `stores/player.ts`（load/play/pause/stop/next/prev/seek/speed/volume + 3 个 ack） |
| 设置（LLM/TTS/缓存） | 有 | **无 UI** | 端点 `/settings`、`/settings/llm/test`、`/cache/info`、`/cache/clear` 存在；`stores/settings.ts` 已写，但全仓库无 `useSettingsStore` 调用点 |
| SSE 事件 | — | 有 | `web/src/api/sse.ts`（`/api/events`） |

结论（接口存在但 UI 未接线）：设置、LLM 连通性测试、缓存查看/清理、音色列表。这与重构方案 §2「Web 缺少完整功能入口」一致，但当前缺口比方案原文更小——分析、阅读、人工归属、播放已接线。

## 5. 测试与构建基线（P0-03 已执行部分）

| 命令 | 结果 | 耗时 |
|---|---|---|
| `.venv\Scripts\python.exe -m pytest -q` | **323 passed / 0 failed / 1 warning**（308 既有 + 15 新增隔离自检） | 244.56 s |
| `npm run test`（`web/`，vitest） | **5 passed**（1 文件，`src/reader/model.test.ts`） | 0.70 s |
| `npm run typecheck`（vue-tsc -b） | 通过，无输出 | — |
| `npm run build`（vue-tsc + vite） | 通过；`dist/index.html` 0.40 kB、CSS 5.58 kB、JS 178.08 kB（gzip 66.06 kB） | 2.92 s |

警告内容：`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated`（来自 fastapi/starlette，与本次改动无关）。

## 6. 章节读取性能基线

原始数据：[`P0_READER_BASELINE.json`](P0_READER_BASELINE.json)。复跑：`.venv\Scripts\python.exe scripts\p0\measure_reader.py --repeat 5 --json docs/reports/refactor/P0_READER_BASELINE.json`（全程临时目录，不接触真实库）。

固定样本：测试小说 A，100 章 / 11,732 字 / 文件 34,560 B / 空库 4,096 B。

| 指标 | 值 |
|---|---|
| `open_book` 冷启动 | 42.23 ms，10 条 SQL，1 次原文读取 |
| `open_book` 热路径（n=5） | 中位 7.94 ms（7.53–10.34），每次 10 条 SQL、1 次原文读取 |
| 单章视图（第 0 / 1 / 99 章） | 47.57 / 47.56 / 54.28 ms，16–18 条 SQL，峰值 ~588 KB |
| 顺序读完全书（100 章） | 897.6 ms，8.98 ms/章，1,416 条 SQL（14.2/章） |

解读（对应重构方案 §2 与任务 P2-03）：

- 每次 `open_book` 都重新读文件并解析（`reader_service.open_book` → `text_processor.encoding.load` + `services.analysis_service.parse_book_text`），章节视图再调用一次 `open_book`，因此每章有 1 次全文读取与约 14 条 SQL。
- 单章视图的 47 ms 含 `tracemalloc` 开销，不能与顺序读取的 8.98 ms/章直接比较；后者才是连续播放的真实单章成本。
- 这组数字是 P2-03「按章读取 + 索引」与 P1「修订/缓存」的对照基线；重构后必须用同一命令、同一 fixture 复测。

## 7. 未执行项（如实）

| 项 | 原因 | 后续门槛 |
|---|---|---|
| `scripts/run_eval.py`（固定小说 A 的 LLM 效果指标） | 需要真实 LLM 凭据与外网；默认套件已禁网 | 有凭据时在隔离数据目录跑一轮，记录 §30 指标 |
| 真实 Edge TTS / MiMo TTS 冒烟 | 需要外网与 MiMo key | 同 P0-03 的「真实外部调用状态表」 |
| 桌面 GUI 冒烟（Qt 窗口） | 需要交互式桌面会话，本轮只做导入级检查 | 人工或后续自动化 |
| 备份/恢复与迁移演练 | 已由 P0-04 补齐：种子库、在线备份、恢复、升级中断重入，见 `MIGRATION_BASELINE.md` | 完成（2026-11-22） |
| 千字级真实库的读取延迟 | 已用 P0-04 种子库（233,472 B）复测，见 `MIGRATION_BASELINE.md` §7 与 `P0_READER_BASELINE_SEED.json`；真实 1.3 MB 用户库仍不碰 | 用户在场时用 `--allow-real-data` 单独测 |

## 8. 复现命令汇总

```powershell
cd D:\Github\xMOD-AAE
.\.venv\Scripts\python.exe -m pytest -q
cd web; npm run test; npm run typecheck; npm run build
cd ..
.\.venv\Scripts\python.exe scripts\p0\measure_reader.py --repeat 5 --json docs/reports/refactor/P0_READER_BASELINE.json
```
