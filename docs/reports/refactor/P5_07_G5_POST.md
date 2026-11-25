# P5-07 交付报告：G5-post 与文档收敛

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-07（主责：验证/后端；依赖：P5-06）。
> 执行时间 2026-11-25。发布候选：git `e8f5862`，干净树。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 无 Qt 安装与真实浏览器复测通过 | 全新 venv 从锁文件安装 44 个包（无 PyQt6/pygame），装 wheel 后跑完整 pytest 与生产 HTTP 流程；浏览器播放用宿主 Chromium 在 P5-05 已通过 | 见 §3 |
| 删除没有降低核心回归覆盖 | 614 passed / 1 skipped（删除的 11 条全部是 Qt 专属或已由 PlaybackSession/ReaderService 用例覆盖） | 见 §3.3 |
| 说明中不再要求手工 PYTHONPATH 或桌面设置 | README 重写为 Web-only；RELEASE 去掉 desktop 组；MODULES 标注桌面端为历史存档 | 见 §4 |

## 2. 发布候选

| 项 | 值 |
|---|---|
| git commit | `e8f586297c64a9e7897d3b4aff8c0d3601954e80`（`dirty=false`） |
| wheel | `xmod_aae-0.1.0-py3-none-any.whl`，317,373 B |
| sha256 | `69646e37ad9bd920cb482cd15c4f15dad16cb214a3efaabfb93327a667c22979` |
| wheel 内容 | 104 条目；`ui/`、`player/`、`main.py`、PyQt6 均为 0；`xmod_aae/web_dist/` 已内置 |
| sdist | `xmod_aae-0.1.0.tar.gz`（审计/重建用） |
| 依赖锁 | `requirements/runtime.lock.txt`，44 个包（含 edge-tts 7.3.1、keyring 25.7.0） |

## 3. G5-post 证据

### 3.1 安装形态（`scripts/p5/verify_release.py`）

- 全新 venv，按锁文件逐包安装 44 个依赖 + wheel；
- 结果：**21/21 检查通过，0 失败**（版本清单、`--check`、页面抓取、`/api/contract`、健康检查、鉴权、静态资源）。

### 3.2 无 Qt 形态（`scripts/p5/verify_no_qt.py`）

- 临时 venv（系统临时目录）+ 锁文件安装 + wheel 安装；
- `sitecustomize` 拦截 PyQt6/pygame 导入；
- 在无 Qt 环境运行完整 pytest；
- 启动服务走生产流程：首页、`/api/contract`、书架、导入、章节、删除、无 token 401。

结果：**614 passed, 1 skipped**；HTTP 流程全部通过（报告 `dist/no-qt/no-qt-report.json`）。

### 3.3 回归覆盖

- 删除的测试：`test_playback_controller.py`（8 条，Qt/pygame 控制器）、`test_desktop_adapter_matches_web_view`、`test_legacy_entry_delegates_to_cli`；
- 同一批语义由 `tests/server/test_playback.py`（PlaybackSession 状态机）、`tests/server/test_reader_service.py`（读侧）覆盖；
- 全量：**614 passed, 1 skipped, 0 failed**（P5-06 后未再增删测试）。

### 3.4 真实浏览器

P5-05 已用宿主 Chromium 验证：播放后按钮转「暂停」、「合成中…」、`/api/audio/.../chunks/0` 返回 206 `audio/mpeg`、console 无报错。P5-06 只删除了桌面端与旧 ACK 兼容层，Web 播放路径与协议测试保持全绿。

## 4. 文档收敛

| 文件 | 变更 |
|---|---|
| `README.md` | 重写为 Web-only：能力、安装、启动、数据目录与凭据、开发、架构、文档入口；删掉 PyQt6/桌面入口/PYTHONPATH 说明 |
| `docs/RELEASE.md` | 去掉 `desktop` 组与「Qt 代码随 wheel 分发」；安装/升级/回退步骤与当前产物一致 |
| `docs/MODULES.md` | 顶部加「P5-06 已退役桌面端」横幅；分层表与 `src/server/` 清单去掉已删模块；`main.py`、播放层、界面层标题标注历史存档 |
| `docs/DEVELOPMENT_PLAN.md` | P5-05 改判通过、P5-06/P5-07 状态与落地事实 |

## 5. 未执行 / 后续

- **P5-08 正式用户库切换**：真实库当前 schema 7（2 本书），需要先备份、在副本上 7→11 演练、确认后再切换；属于改动真实数据，等待明确授权。
- 云端 LLM 的 key 当前 401（`****-456`），属用户凭据，更新后可用；不影响本轮发布形态。

## 6. 复现命令

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\p5\build_release.py --out dist\release --web-dist web\dist
.venv\Scripts\python.exe scripts\p5\verify_release.py --wheel dist\release\artifacts --out dist\verify
.venv\Scripts\python.exe scripts\p5\verify_no_qt.py --out dist\no-qt
```
