# xMOD-AAE

> 重构方向：保留 Python、SQLite 与现有 LLM/TTS 接入，逐步收敛到 Vue Web + 本地 FastAPI。架构、数据迁移和 Qt 退役条件见 [重构方案](docs/REFACTOR_PLAN.md)，任务拆分与依赖见 [详细开发计划](docs/DEVELOPMENT_PLAN.md)。下文描述当前实现，目标方案尚未完成。

## 项目定位

把中文 txt 小说变成「按角色分音色、逐句播放」的有声书：本地解析文本、用 LLM 做说话人归属与角色画像、按角色分配音色、合成并顺序播放。

能力要点（均为代码中已实现的行为）：

- **文本结构化**：编码探测 → 章节切分（`第X章` / `第X卷` / `Chapter N`）→ 段落 → 段内对白/旁白分段；分段结果落库到 `chapters` / `segments`，带全书偏移与段内偏移两套坐标。
- **V2 分析流水线**：语义切块（章节/场景/对白转换/段落优先级）→ Context 预算组装 → LLM 结构化分析 → 角色解析（alias/称呼/代词）→ 五级校验 → 叙事状态与记忆分层 → 局部重新分析 → 版本记录（`src/analysis_pipeline/`，11 个模块）。
- **双 TTS 引擎**：`edge-tts`（内置 29 个中文音色，无需密钥）与小米 MiMo TTS（内置音色 `Chloe`；`voicedesign` 模式由角色画像生成自然语言音色描述）。驱动以 `TTSDriver` + `DriverManager` 抽象，缓存键包含 driver 与 voice_params。
- **两套前端，共用一个核心**：PyQt6 桌面端（`python src/main.py` / `python -m src.main`）与 FastAPI + Vue3 Web 端（`python -m src.server.run`），两端共用同一份 `storage` / `tts_engine` / `analysis_pipeline` / 数据库与缓存目录。
- **密钥隔离**：`mimo_api_key` / `llm_api_key` 走系统凭据库（keyring），不可用时降级到 `secrets.json`，不写入 `settings` 表。

## 架构总览

```text
                    ┌─────────────────────────────┐        ┌──────────────────────────────┐
                    │  桌面端（PyQt6 + pygame）    │        │  Web 端                       │
                    │  src/main.py → src/ui/*      │        │  web/dist（Vue3 + Pinia）      │
                    │  player/playback_controller  │        │  src/server/*（FastAPI + SSE） │
                    └──────────────┬──────────────┘        └───────────────┬──────────────┘
                                   │                                       │
                    直接函数调用    │                                       │  HTTP /api/* + /api/events(SSE)
                                   ▼                                       ▼
        ┌────────────────────────────────────────────────────────────────────────────────────┐
        │  共享核心（两端同一份代码、同一份数据目录）                                          │
        │                                                                                    │
        │   services/analysis_service.py  ← 应用服务层（解析落库 / 全量分析 / 局部重分析）      │
        │   analysis_pipeline/*           ← V2 流水线（chunk→context→analyzer→resolution→…）  │
        │   text_processor/*              ← 编码 / 章节 / 对白分段                            │
        │   tts_engine/*                  ← segment_builder / cache_manager / preloader /     │
        │                                    drivers(edge-tts, mimo)                          │
        │   character_engine/*            ← llm_analyzer / voice_mapper / voice_design /      │
        │                                    character_store(V1 表)                           │
        │   storage/*                     ← AnalysisRepository（V2 表）+ 幂等迁移              │
        │   config.py / secret_store.py   ← %APPDATA%/xMOD-AAE 路径与密钥                     │
        └────────────────────────────────────────────────────────────────────────────────────┘
                                   │
                                   ▼
                  %APPDATA%/xMOD-AAE/{store.db, cache/, books/, secrets.json}
```

桌面端由 `PlaybackController` + `ChunkQueue`（QThread）驱动 pygame；Web 端由无头 `PlaybackSession` 做决策（排序/预载/何时起播），实际播放交给浏览器 `HTMLAudio`，播放进度由客户端 ack 回注服务端。

## 环境准备

- Python 3.11（`requirements.txt` 只给下限，未固定上限；本仓库 `.venv` 为 3.11.4，下述测试与冒烟均在其中通过）。
- 安装 Python 依赖：

```bash
pip install -r requirements.txt
```

依赖清单：`PyQt6`、`edge-tts`、`pygame`、`chardet`、`mutagen`、`httpx`、`keyring`、`pytest`、`fastapi`、`uvicorn[standard]`、`python-multipart`。

- ffmpeg 为可选：仅 MiMo 驱动用它把 WAV 转 MP3（`tts_engine/audio_converter.py`）。缺失时 MiMo 合成的音频按 `.wav` 落盘（同缓存键），依旧可播放；Edge TTS 不依赖 ffmpeg。可在设置里填写 ffmpeg 路径（`ffmpeg_path`），留空则用 PATH 中的 `ffmpeg`。
- 前端依赖（仅 Web 端需要）：

```bash
cd web && npm install
```

## 运行方式

### 桌面端

入口是 `src/main.py` 的 `main()`，它以 `from ui.main_window import MainWindow` 这种不带包前缀的方式导入模块。因此二选一：

```bash
# 方式一：在 src 目录下直接运行（无额外环境变量）
cd src
python main.py

# 方式二：仓库根目录运行，需把 src 加进 PYTHONPATH
set PYTHONPATH=src          # PowerShell: $env:PYTHONPATH='src'
python -m src.main
```

在仓库根目录直接执行 `python -m src.main` 而不设置 `PYTHONPATH` 会以 `ModuleNotFoundError: No module named 'ui'` 退出——桌面端没有 `src/server/bootstrap.py` 那样的路径注入，`run.py` / `dev_server.py` / `tests/conftest.py` 才有。

### Web 端（生产形态：单进程同时托管 API 与静态页面）

```bash
set PYTHONPATH=src          # run.py 需要能 import src.server.*
python -m src.server.run --port 8765 --no-browser --token <自定义 token>
```

`src/server/run.py` 的参数：

| 参数 | 含义 |
|---|---|
| `--port` | 端口；`0`（默认）时自动挑一个空闲端口 |
| `--no-browser` | 不自动打开浏览器；缺省在 `/api/health` 就绪后自动打开 |
| `--token` | 一次性访问 token；缺省随机生成 |

启动后会打印/打开形如 `http://127.0.0.1:<port>/?token=<token>` 的地址（`--no-browser` 时把地址打到 stderr）。页面首次加载会把 URL 里的 token 吸收进 `localStorage` 并从地址栏抹掉，之后所有请求带 `X-Auth-Token` 头；SSE 用查询参数 `token`（`EventSource` 不能自定义头）。服务端只托管 `web/dist`（未构建时 `/api/*` 仍可用，页面无法访问）。

### Web 端（开发形态）

```bash
# 终端 1：固定 127.0.0.1:8765 的后端
set PYTHONPATH=src                      # PowerShell: $env:PYTHONPATH='src'
python scripts/dev_server.py            # 加 --reload 走 uvicorn 热重载，--port 换端口

# 终端 2：Vite 开发服务器（127.0.0.1:5173，/api 代理到 8765）
cd web && npm run dev
```

`npm run build` = `vue-tsc -b && vite build`，产物写入 `web/dist`（`base: './'`），由 `src/server/app.py` 静态托管并做 SPA history 回退。

## 数据与配置位置

所有运行时数据都在 `%APPDATA%/xMOD-AAE`（`src/config.py::get_app_data_dir()`；取不到 `APPDATA` 时退回用户主目录）。需要隔离实例、迁移演练或测试时，设置环境变量 `XMOD_AAE_DATA_DIR` 即可把下表全部路径改到该目录：

| 路径 | 内容 |
|---|---|
| `store.db` | SQLite 库：`books` / `characters` / `voice_map` / `settings`（V1 表）+ `chapters` / `segments` / `scenes` / `scene_characters` / `character_aliases` / `character_states` / `relationships` / `narrative_states` / `analysis_results` / `processing_history` / `memory_items` / `analysis_versions`（V2 表，`PRAGMA user_version = 3`） |
| `cache/` | TTS 音频缓存，文件名 = `md5(...)` 摘要 + 扩展名，摘要内容为 `driver_id / voice / json(voice_params) / text / speed` 拼接（ffmpeg 缺失时同键 `.wav`） |
| `books/` | 导入书籍的副本，命名为 `<book_id>.txt` |
| `secrets.json` | keyring 不可用时的密钥降级存储 |

密钥规则（`src/secret_store.py` + `character_engine/character_store.py`）：

1. 只有 `mimo_api_key` 与 `llm_api_key` 走密钥通道（`is_secret_key()` 判定），其余设置一律进 `settings` 表。
2. 读取优先 keyring，取不到再读 `secrets.json`；写入优先 keyring，失败才写文件；`set_setting` 遇到密钥键会顺便把同名行从 `settings` 表里删掉。
3. 设置接口（GUI 设置对话框 / Web `PUT /api/settings`）空值表示清除该密钥。

## 测试

```bash
# Python：323 个用例（桌面端逻辑、分析流水线、存储、服务端端点/播放/预载、P0 隔离自检）
.venv\Scripts\python -m pytest tests/            # 或：python -m pytest tests/

# 前端：vitest（当前为 buildRuns 与 Python 黄金 JSON 的对拍）
cd web && npm run test

# 前端类型检查
cd web && npm run typecheck

# V2 分析评估（对固定测试小说 A：跑真实 LLM，输出 §30 指标并做门禁）
python scripts/run_eval.py
python scripts/run_eval.py --limit-chapters 2 --no-gate
```

注：本次实际执行过的是 `python -m pytest tests/`（307 passed）与 `vue-tsc -b`（前端类型检查通过）。桌面端入口的两种写法在无头环境下实测可启动并驻留。Web 端启动链路实测到「应用初始化完成 + 新建库迁移到 `user_version = 3`」，但**未能完成 HTTP 冒烟**：本次执行环境禁止进程绑定监听套接字（`uvicorn` 报 `[Errno 13] error while attempting to bind`），因此本机未验证 `/api/health`。`npm run test` / `npm run dev` / `npm run build` 与 `scripts/run_eval.py` 的命令形式分别从 `web/package.json`、`web/vite.config.ts`、`scripts/run_eval.py` 的 argparse 读出；其中 `vitest` 在本环境无法启动（esbuild 子进程 `spawn EPERM`），`run_eval.py` 需要真实 LLM 凭据。

`scripts/run_eval.py` 的门禁规则（`METRIC_FLOORS` / `METRIC_CEILINGS`）：`speaker_accuracy ≥ 0.95`、`character_resolution_accuracy ≥ 0.95`、`dialogue_coverage ≥ 1.0`、`scene_accuracy ≥ 0.80`、`unknown_speaker_rate ≤ 0.10`、`unknown_character_rate ≤ 0.10`、`validation_failure_rate ≤ 0.10`；任一不达标打印 `gate_fail` 并返回退出码 1。`--no-gate` 只打印指标（含未达标项数）并恒返回 0，用于调参；`--speaker-accuracy-min` / `--dialogue-coverage-min` 可临时改两项下限。

评估用的 LLM 配置来自 `--llm-mode/--llm-endpoint/--llm-api-key/--llm-model`，未给时读环境变量 `XMOD_LLM_MODE` / `XMOD_LLM_ENDPOINT` / `XMOD_LLM_API_KEY` / `XMOD_LLM_MODEL`（`llm_mode` 默认 `cloud`，此时缺端点或密钥直接返回 2）。对非 `test-novel-a` 的任意 txt 只输出统计信息，不计算指标。默认使用临时 SQLite，`--db` 可指定落盘位置。

`scripts/capture_reader_golden.py` 用确定性 DB 状态重新生成 `tests/fixtures/golden/chapter_views.json`（章节视图黄金契约，供 `tests/server/test_reader_service.py` 与前端 `web/src/reader/model.test.ts` 共用）；改动 `reader_service` / `parse_book_text` 的输出形状后需重新生成。

## 目录结构

```text
xMOD-AAE/
├── README.md                  # 本文档
├── Plan.md                    # 产品规划（含后续路线）
├── requirements.txt
├── docs/
│   ├── MODULES.md             # 当前逐模块参考（权威）
│   ├── MODULES_SUMMARY.md     # 一页索引
│   └── xMOD-AAE_V2_开发参考文档.md  # V2 设计参考
├── src/
│   ├── main.py                # 桌面端入口
│   ├── config.py              # 数据目录与 V2 参数默认值
│   ├── secret_store.py        # 密钥存储（keyring → 文件降级）
│   ├── text_processor/        # encoding / chapter / dialogue
│   ├── analysis_pipeline/     # models, chunk_builder, scene_detector, context_builder,
│   │                          # analyzer, resolution, validator, state_manager,
│   │                          # memory_manager, version_manager, pipeline
│   ├── services/              # analysis_service（应用服务层 + parse_book_text）
│   ├── storage/               # repository（V2 数据访问）+ migrations（user_version）
│   ├── character_engine/      # character_store / llm_analyzer / voice_mapper / voice_design
│   ├── tts_engine/            # segment_builder / cache_manager / preloader / voice_registry /
│   │                          # edge_tts_client / audio_converter / drivers/
│   ├── player/                # playback_controller / chunk_queue / audio_player（桌面端）
│   ├── ui/                    # PyQt6：main_window, bookshelf, chapter_list, reader_view,
│   │                          # control_bar, character_panel, settings_dialog,
│   │                          # speaker_assign_dialog
│   └── server/                # FastAPI：app / run / deps / hub / auth / config / bootstrap /
│                              # reader_service / playback / analysis_jobs / preloader /
│                              # endpoints（books, chapters, characters, playback, analysis,
│                              # settings, voices, cache）
├── web/                       # Vue3 + Pinia（api/, audio/, reader/, stores/, components/, views/）
├── scripts/                   # run_eval.py / dev_server.py / capture_reader_golden.py
└── tests/                     # pytest 套件 + fixtures（测试小说 A、黄金 JSON、种子库）
```

逐模块签名、数据表清单、端到端数据流与关键不变量见 `docs/MODULES.md`。

## 已知限制

以下限制都能在当前代码里直接看到，不是路线图而是现状：

- **只支持 txt**：Web 导入端点显式拒绝非 `.txt` 文件；桌面端文件对话框也是 `*.txt`。mobi / pdf 未实现（`Plan.md` 中列为后续项）。
- **MiMo 内置音色表只有 `Chloe`**：`tts_engine/drivers/mimo_driver.py` 里的 `_MIMO_VOICES` 只有一项，注释说明需向官方确认完整列表后补全；因此 MiMo 下多角色区分主要依赖 `voicedesign` 的音色描述。
- **ffmpeg 缺失时保留 WAV**：MiMo 合成的 WAV 会以同缓存键的 `.wav` 落盘，`CacheManager` 与时长读取按扩展名分派；此时缓存目录同时存在 `.mp3` / `.wav` 两类文件。
- **缓存上限是软约束**：`enforce_size_limit()` 只在「每次实际合成之后」（`tts_engine/preloader.py`）与 `GET /api/cache/info`、GUI 保存设置时触发，按访问时间从旧到新删除直到低于 `max_size_mb`（默认 500MB）；它不是后台常驻的容量守卫，超限期间可能短暂高于上限。
- **场景是「规则边界 + LLM 描述」的混合体**：`scene_detector` 是纯正则候选（时间词/地点词/移动动词 + 章节起点），落库的 `scenes` 行由 LLM 输出驱动，其 `start_offset` / `end_offset` 直接取整个 chunk 区间，`confidence` 为「规则置信度 ×0.4 + LLM 自评 ×0.6」。LLM 声明的场景在场角色会写入 `scene_characters`（schema v3）并回填 `character_id`，但该表只用于缩小称呼解析的候选范围，未参与切分。
- **记忆检索是名字/别名子串匹配**：`memory_manager` 用候选实体与已知角色名/别名在 chunk 文本中做包含判断（外加 `pinned` 常驻与 `last_seen` 冷热切换），没有向量检索或语义相似度。
- **局部重分析会向后传播**：重分析命中的 chunk 之后（默认上限 200 个 chunk）会一并重跑，因为后续 chunk 的对白归属与叙事状态依赖前文；命中位置很靠前时范围会显著变大。
- **LLM 是硬依赖**：未配置 Ollama 或云端 API 时角色分析直接报错（`RuntimeError`），不会退化成规则版「未知」角色；Web 端分析是全局单任务，重复启动返回 409。
- **Web 端为单用户单会话**：SSE hub 与播放会话都是进程内单例，没有多用户/多标签页的会话隔离（`paused` / `playing` 状态共享）。
- **`ready` 事件前端未接线**：服务端会广播非目标 chunk 的 `ready`，`web/src/stores/player.ts` 未处理该事件，仅靠 `play` 事件驱动播放。
- **桌面端正文点击未接线**：`ui/reader_view.py` 会发 `chunk_clicked` 信号，但 `ui/main_window.py` 未连接它——「点击正文定位到该句」目前只在 Web 端实现。
