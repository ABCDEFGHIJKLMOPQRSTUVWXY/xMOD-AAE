# P5-01 交付报告：生成可安装的发布候选

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-01（主责：后端/验证；依赖 P4-08、P3-02）。
> 实现提交：`bb99aa9`；发布候选从该提交的干净树构建（`git.dirty=false`）。
> 验证时间 2026-11-25；环境 Windows 11 + Python 3.11.4。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 干净目录可安装和启动 | 空 venv → 按锁定文件装 44 个依赖 → 装 wheel → console script 启动 | `dist/verify/verify-report.json` 21/21 通过，47 个包 |
| 静态资源与 API 同版本 | Vue 页面打进 `xmod_aae/web_dist`；`--check` 与 `/api/contract` 四元组一致 | 首页与 wheel 内 `index.html` 逐字节一致（`d3caeb27…`）；契约 1 / `bd288d5a5b9b8019` |
| 缺构建产物/驱动配置/目录权限有明确错误 | `diagnostics.py` 分致命/阻塞/警告；`--check --strict` 退出码 2；发布入口缺页面拒绝启动并给构建命令 | 4 条测试 + 手工命令 |
| 版本清单关联迁移版本与契约版本 | `release.py` 四元组；`release-manifest.json` 落盘 | `schemaVersion=11`、`contractVersion=1`、`contractDigest=bd288d5a5b9b8019` |
| 不依赖仓库 cwd / Vite / 路径注入 | 安装形态 `repoRoot=null`、`webDistSource=package` | `--check` 输出；无关目录启动 |
| 回归不被破坏 | 全量 pytest | 617 passed（608 基线 + 9 新增） |

结论：P5-01 完成。发布候选由 `build_release.py` 在暂存树生成，`verify_release.py` 在空 venv 中
按锁定文件重装并走通「安装 → 自检 → 起服务 → 页面/契约对拍」。

## 2. 交付物

| 文件 | 作用 |
|---|---|
| `src/xmod_aae/release.py` | 版本四元组：应用 / 契约版本与摘要 / 数据库迁移版本 / Python 要求 |
| `src/xmod_aae/diagnostics.py` | 数据目录可写、前端产物、ffmpeg 三项启动诊断 |
| `src/xmod_aae/paths.py` | 新增 `web_dist_source()`：env / package / source-tree / missing |
| `src/xmod_aae/cli.py` | 修复启动 URL 的 `token` 未定义；新增 `--strict`、`--api-only`；启动前诊断 |
| `scripts/p5/build_release.py` | 暂存树 → 打包页面 → wheel/sdist → `release-manifest.json` |
| `scripts/p5/freeze_lock.py` | 生成 `requirements/runtime.lock.txt`（core + web 依赖闭包） |
| `scripts/p5/verify_release.py` | 干净 venv 安装与端到端对拍（联网按锁装；`--offline` 走本机复制） |
| `scripts/p5/xmod-aae.ps1` | Windows 启停助手 start/status/logs/stop（状态与日志在数据目录） |
| `requirements/runtime.lock.txt` | 44 个 `name==version` |
| `docs/RELEASE.md` | 安装 / 升级 / 启动 / 排障 |
| `tests/test_release_candidate.py` | 9 条：版本绑定、`--check`、strict、拒绝启动、token 回归、诊断、锁定、构建 |

## 3. 产物与版本清单

```json
{
  "git": {"commit": "bb99aa9fa7f25661e1a26680d619b16a7e6e0b06", "dirty": false},
  "release": {"distribution": "xmod-aae", "version": "0.1.0", "requiresPython": ">=3.11",
              "contractVersion": 1, "contractDigest": "bd288d5a5b9b8019", "schemaVersion": 11},
  "artifacts": [
    {"file": "xmod_aae-0.1.0-py3-none-any.whl", "bytes": 351900,
     "sha256": "54ebc160e6691b1038edc6025a2ea798f152aa6256db72acd8546a63d670c445"},
    {"file": "xmod_aae-0.1.0.tar.gz", "bytes": 308809,
     "sha256": "050451f7d4ae98616903640028d253bc5978bd54cf534e1cc542ef62cb555fae"}
  ],
  "web": {"files": 3, "indexSha256": "d3caeb27f59c8713a992962917d8ace9600467b14244dc1a325ec10e314f889b"}
}
```

- wheel 内页面与 `web/dist` 同字节；`/assets/index-CCMbniOC.js` 240,595 字节随包分发。
- 构建在暂存树（`dist/release/stage`）进行，源码树不产生 `build/`、`egg-info` 残留。
- 清单记录构建时的 git 提交与是否脏树；本次为提交 `bb99aa9`、`dirty=false`。

## 4. 干净安装验证（21 项）

步骤：新建 venv → 按 `requirements/runtime.lock.txt` 逐个 `pip install --no-deps`（44/44 成功）→
`pip install --no-deps` wheel → 从无关目录执行 `--check --strict` → console script 起服务 → HTTP 对拍。

| 检查 | 结果 |
|---|---|
| venv 创建 / wheel 安装 / 依赖 47 个 | 通过 |
| 未安装 Qt/pygame（`find_spec` 为空） | 通过 |
| `--check` 退出码 0、输出可解析 | 通过 |
| `repoRoot = null`、`webDistSource = package` | 通过 |
| 页面来自 `site-packages/xmod_aae/web_dist` | 通过 |
| console script `xmod-aae --version` → `xmod-aae 0.1.0` | 通过 |
| 首页 200、与 wheel 内页面同哈希 | 通过 |
| `/assets/index-CCMbniOC.js` 200、与包内文件同哈希 | 通过 |
| `/api/contract` 200，版本 1、摘要 `bd288d5a5b9b8019` 与清单一致 | 通过 |
| `/api/books` 带 token 200、不带 token 401 | 通过 |
| `apiRoutes = 44`、`schemaVersion = 11` | 通过 |

原始记录：`dist/verify/verify-report.json`。

## 5. 启动诊断与显式错误

| 场景 | 行为 | 证据 |
|---|---|---|
| 数据目录不可写 | 退出码 2，stderr 指明路径与原因（权限/空间/只读） | `test_diagnostics_explain_unwritable_directory` |
| 缺前端产物（`--check --strict`） | 退出码 2，JSON 里 `diagnostics.blocking` 说明缺哪条路径 | `test_check_strict_fails_without_web_dist` |
| 缺前端产物（启动） | 拒绝启动，提示 `npm run build` / `--web-dist` / `--api-only` | `test_serve_refuses_to_start_without_web_dist` |
| 缺 ffmpeg | 只警告，说明退回 WAV；不阻断启动 | `test_ffmpeg_status_reports_fallback` |
| 启动 URL 的 token | 取自 `config.token`（修复前引用未定义变量，启动即 NameError） | `test_serve_prints_configured_token` |

## 6. 依赖锁定

- `requirements/runtime.lock.txt`：44 个包（core 8 个根 + `web` 组及传递依赖），由
  `scripts/p5/freeze_lock.py` 从已验证环境（`.venv` + 含 keyring 的临时 venv）解析写出，sha256 `d2c12b03…`。
- 本机 `.venv` 未安装 `keyring`（声明在 pyproject、代码可回退），本次在临时 venv 解析其闭包后一并锁定；
  干净安装验证里 44/44 安装成功，服务与 `keyring` 共存启动通过。
- 离线复核：`verify_release.py --offline` 从本机 site-packages 复制闭包；断网且无本地依赖时无法验证，保留说明。
- 环境注意：本机 pip 缓存命中后会返回 304 并卡住（pip 23/26 均复现），验证脚本统一加 `--no-cache-dir`；
  这是环境卫生，不是产品缺陷。

## 7. Windows 启停助手

实测序列（venv 解释器 + 临时数据目录）：

```text
start  → 已启动：pid=69420 url=http://127.0.0.1:6973/?token=…
status → pid=69420 alive=True health=True url=…
logs   → INFO: Uvicorn running on http://127.0.0.1:6973
stop   → 已停止：pid=69420（venv 启动器 + uvicorn 子进程）
```

- 停止依据：venv 的 `python.exe` 是启动器，uvicorn 在子进程里；从日志读 `Started server process [pid]` 一并停止，
  停止后 `/api/health` 不再响应、状态文件删除。
- 脚本以 UTF-8 BOM 保存，Windows PowerShell 5.1 与 PowerShell 7 都能读中文。

## 8. 回归与提交

- `pytest`：617 passed（608 基线 + 9 新增）。
- 实现提交：`bb99aa9`（13 个文件，+1717/−16），发布候选即由该提交的干净树构建。
- `vue-tsc`/`vite build`：本轮未改前端源码，沿用 P4-08 的生产构建（`web/dist`，2026-11-25 01:49）。

## 9. 未执行

- 真实 LLM / Edge / MiMo 与真实 Chromium 的发布候选复测：属 G5-pre（P5-05）。
- 无 Qt 环境的完整业务验收：属 P5-02。
- 正式用户库迁移：属 P5-08；本轮不触碰真实数据。

## 10. 复核命令

```powershell
.venv\Scripts\python.exe scripts\p5\build_release.py --out dist\release
.venv\Scripts\python.exe scripts\p5\verify_release.py --wheel dist\release\artifacts --out dist\verify
.venv\Scripts\python.exe -m pytest tests\test_release_candidate.py -q
```
