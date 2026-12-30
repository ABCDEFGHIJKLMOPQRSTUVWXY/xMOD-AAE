# xMOD-AAE — 本地有声书阅读器

> 单一前端：Vue 3 Web + 本地 FastAPI（P5-06 起 Qt 桌面端已退役）。
> 书、模型与语音数据都留在本机；服务只监听 `127.0.0.1`，用一次性 token 打开页面。

## 能力

- 导入 TXT（自动识别编码），按章节/段落/对白切分；
- LLM 角色分析与对白归属，人工纠错与重新分析；
- Edge TTS / MiMo TTS 音色分配、合成缓存与连续播放；
- 配音工作台（Studio，M1/M2）：粘贴剧情文本 → 切句/规则分角或 AI 标注 → 句级音色/情绪/音高偏移/语速/停顿 → 逐句试听、生成历史与锁定 → 整段导出 MP3/WAV + 时间轴/SRT（纯云端 MiMo；M2 支持试音/上传样本固化 voiceclone、批量取消与缓存清理）；
- 书架、阅读进度、任务面板与设置；
- 通过 `X-Contract-Version` 做前后端契约协商，数据库版本化迁移（当前 13）。

## 安装（发布候选）

```powershell
py -3.11 -m venv D:\apps\xmod-aae
D:\apps\xmod-aae\Scripts\python.exe -m pip install --upgrade pip
D:\apps\xmod-aae\Scripts\python.exe -m pip install "D:\dist\xmod_aae-0.1.0-py3-none-any.whl[web]"
```

- `[web]` 必需（带来 `uvicorn`）；wheel 已内置 Vue 生产页面，不需要仓库目录或 `PYTHONPATH`。
- 可复现依赖组合：`requirements/runtime.lock.txt`（`pip install -r` 即可）。

## 启动与自检

```powershell
xmod-aae                        # 随机端口 + 一次性 token，自动打开浏览器
xmod-aae --no-browser --port 8765 --data-dir D:\xmod-data
xmod-aae --check                # 版本清单、路径解析、启动诊断（不监听）
xmod-aae --check --strict       # 缺页面/数据目录不可写时退出码 2
```

启动助手（PowerShell）：`scripts/p5/xmod-aae.ps1` 提供 `start/status/logs/stop`。

## 数据与凭据

- 默认数据目录：`%APPDATA%\xMOD-AAE`（可用 `--data-dir` 改）。
- `store.db`（SQLite）、`books/`（原书）、`cache/`（音频）、`secrets.json`（凭据回退文件）。
- Studio（M1/M2）：角色音色样本与导出文件在 `studio/`，合成缓存与生成历史音频在 `cache/studio/`（schema 13 的 `studio_*` 五表；M2 给角色/行增加来源列）。
- 凭据优先放 Windows 凭据管理器（keyring），不可用时回退 `secrets.json`；
  `GET /api/settings` 只返回空串与 `has_*` 布尔，不回明文。
- 升级/回退与保留策略见 `docs/reports/refactor/ROLLBACK_RUNBOOK.md`。

## 开发

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[web,dev]"
cd web; npm install; npm run build; cd ..
$env:PYTHONPATH = "src"; .venv\Scripts\python.exe -m xmod_aae --no-browser --port 8765
.venv\Scripts\python.exe -m pytest -q
```

- 前端开发：`cd web; npm run dev`（Vite 代理到本地 API）；生产页面 `npm run build`。
- 发布与验证脚本：`scripts/p5/`（构建、安装验证、无 Qt 验证、迁移演练、回退演练、真实链路冒烟）。

## 架构

```
web/ (Vue 3 + Pinia)  →  src/server (FastAPI, SSE)  →  src/services/analysis_service, reader_service, playback
                               │                        src/analysis_pipeline, storage, tts_engine
                               │                        src/studio（配音工作台：切句/参数/渲染/导出）
                               └── src/xmod_aae (CLI / 发布清单 / 诊断 / 路径)
```

- 播放：服务端 `PlaybackSession` 决策（排序/预载/起播/ACK），浏览器 `HTMLAudioElement` 实际出声；
- 合成：`tts_engine` 驱动（edge-tts、MiMo）+ 内容寻址缓存；
- 迁移：`src/storage/migrations.py` 按 `PRAGMA user_version` 升级，旧程序打开新库会被拒绝。

## 文档

- 发布与排障：`docs/RELEASE.md`
- 模块说明：`docs/MODULES.md`（桌面端章节为历史存档）
- 重构计划与状态：`docs/DEVELOPMENT_PLAN.md`
- P5 证据：`docs/reports/refactor/`（发布、无 Qt、迁移、回退、门槛审查、Qt 退役）
- 配音工作台：`docs/design/TTS_STUDIO_SOLUTION.md`（M1 方案与实现记录）、`docs/research/TTS_STUDIO_EVALUATION.md`（选型调研）
