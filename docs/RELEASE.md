# xMOD-AAE 发布候选：安装、升级与启动

适用对象：P5-01 生成的发布候选（应用 0.1.0 / 契约 1 / 数据库 11）。验证环境：Windows 11 + Python 3.11.4；Linux/macOS 未验证。

> M1（Studio，2026-12-28）与 M2（2026-12-30）之后：数据库迁移目标为 **13**（M1 新增 `studio_*` 五表；M2 在 `studio_roles`/`studio_lines` 增补来源列）、契约仍为 **1** 但 `schemaDigest` 现为 `fcdd3a1663272908`（M2 新增标注/样本/缓存等 DTO 后；M1 时为 `21dee498242a748f`，增补 `rateMode` 后为 `7914266208645332`）。下文产物清单与版本清单仍是 P5-01 候选；重新发布时按 `scripts/p5/build_release.py` 重建 wheel/清单并重新生成 `--check` 对拍值。

## 1. 产物

| 文件 | 用途 |
|---|---|
| `xmod_aae-0.1.0-py3-none-any.whl` | 安装包（含 Vue 生产页面 `xmod_aae/web_dist`） |
| `xmod_aae-0.1.0.tar.gz` | 源码包（只用于审计/重建，不用于安装） |
| `release-manifest.json` | 版本清单：应用/契约/数据库版本、sha256、构建时的 git 提交、页面文件哈希 |

wheel 里的页面就是 `web/dist` 的字节副本；安装后不再依赖仓库目录、Vite 开发服务器或 `PYTHONPATH`。

## 2. 安装

```powershell
py -3.11 -m venv D:\apps\xmod-aae
D:\apps\xmod-aae\Scripts\python.exe -m pip install --upgrade pip
D:\apps\xmod-aae\Scripts\python.exe -m pip install "D:\dist\xmod_aae-0.1.0-py3-none-any.whl[web]"
```

- `[web]` 是必需的：它带来 `uvicorn`。不装它时服务能导入但不能监听端口。
- 依赖组：核心依赖 + `web` 组（`uvicorn`）；P5-06 起不再有 `desktop` 组。
- 可复现的依赖组合见 `requirements/runtime.lock.txt`（44 个包，全部 `name==version`）：

```powershell
D:\apps\xmod-aae\Scripts\python.exe -m pip install -r requirements\runtime.lock.txt
```

## 3. 启动与自检

```powershell
xmod-aae                      # 随机空闲端口 + 一次性 token，自动打开浏览器
xmod-aae --no-browser --port 8765 --data-dir D:\xmod-data
xmod-aae --check              # 打印版本清单、路径解析与启动诊断（不监听端口）
xmod-aae --check --strict     # 同上；缺页面/数据目录不可写时退出码 2
```

- 服务只监听 `127.0.0.1`；访问 URL 里的 `token` 是一次性本机令牌，浏览器打开后即可用。
- `--check` 的 JSON 里有四个版本字段，可直接与 `release-manifest.json` 的 `release` 段对拍：
  `version` / `contractVersion` / `contractDigest` / `schemaVersion`。
- 静态资源解析顺序：`--web-dist` / `XMOD_AAE_WEB_DIST` → 包内 `xmod_aae/web_dist` → 源码树 `web/dist`。
  安装形态下 `webDistSource` 应为 `package`。

## 4. 数据目录与升级

- 默认数据目录：`%APPDATA%\xMOD-AAE`（`store.db`、`books/`、`cache/`、`secrets.json`）。
- 升级：停旧进程 → 备份数据目录 → `pip install -U 新的 wheel` → 启动。迁移在启动时幂等执行，
  只增不改；从旧库升级到 `schemaVersion=13` 的流程属 P5-03 的迁移演练 + M1 的 v11→v12（`studio_*` 五表）与 M2 的 v12→v13（角色/行来源列与回填）自动升级。
- 回退：保留旧 wheel 与切换前备份，重装旧 wheel 并用旧备份启动；完整回退与保留策略见 P5-04。

## 5. Windows 启停助手

```powershell
.\scripts\p5\xmod-aae.ps1 start   -Python D:\apps\xmod-aae\Scripts\python.exe
.\scripts\p5\xmod-aae.ps1 status
.\scripts\p5\xmod-aae.ps1 logs    -Tail 80
.\scripts\p5\xmod-aae.ps1 stop
```

- 状态与日志写在数据目录：`logs\server-*.out.log` / `server-*.err.log`，进程记录 `.release-run.json`。
- `.release-run.json` 里有带 token 的访问 URL：能读它的人就能操作本机页面，按用户目录权限保管。
- 助手不写注册表、不装 Windows 服务、不改防火墙。

## 6. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动即退出，提示「前端构建产物缺失」 | 分发包里没有 `web_dist/index.html` | 用官方 wheel；或 `--web-dist` 指向已构建目录；纯 API 调试加 `--api-only` |
| 启动即退出，提示「数据目录不可写」 | 目录权限/只读盘/空间不足 | 换 `--data-dir` 或修权限；`--check` 会给出具体路径 |
| 页面 404 / 空白 | 用了源码树但没有 `web/dist` | 在 `web/` 跑 `npm run build`，或用发布 wheel |
| 提示未找到 ffmpeg | PATH 里没有 ffmpeg | 仍可播放（WAV 回退）；装 ffmpeg 后 MiMo 输出转 MP3 |
| 端口被占用 | 固定端口已被使用 | 不传 `--port`（自动选择）或换端口 |
| 启动后立刻要求登录/token | 缺 `?token=` | 用启动时打印的完整 URL |

## 7. 已知边界

- P5-06 起 wheel 不再包含 `ui`/`player` 或 Qt 依赖；安装后只有 Web 形态。
- `legacyClientsAllowed` 仍为 `true`（旧客户端过渡窗口）；P5-06 关闭。
- 真实 LLM / Edge / MiMo 与真实 Chromium 的发布候选复测属 P5-02～P5-07 的门槛，本文件只覆盖安装与启动。
