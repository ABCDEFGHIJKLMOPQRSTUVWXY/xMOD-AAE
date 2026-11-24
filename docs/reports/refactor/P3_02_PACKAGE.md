# P3-02 交付报告：标准 Python 包、CLI 与 Web 依赖边界

> 生成：2026-11-22。基线 HEAD：`6e5797a`（P2-01）+ 本轮 P3-01 未提交改动。
> 本机沙箱为「部分强制」：子进程不能写仓库子目录、不能起带管道的子进程（详见 §5）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 不装 PyQt6/pygame 可导入核心、建应用、访问健康接口 | 核心与 UI 彻底分离：`src/xmod_aae/` 不导入 `ui/`、`player/`、PyQt6、pygame | `test_core_app_works_without_qt_or_pygame`（meta_path 阻断 + /api/health 200） |
| 不依赖手工 PYTHONPATH | `pyproject.toml` 声明 src-layout 包与 console script，入口模块自带 `__main__` | `test_pyproject_declares_package_boundary`、`test_staged_layout_runs_from_any_cwd` |
| 任意工作目录启动 | 静态资源与数据目录不再依赖 cwd：环境变量 → 包内 → 源码树三级解析 | `test_cli_check_from_arbitrary_cwd`、`test_staged_layout_runs_from_any_cwd` |
| 旧入口只做过渡适配 | `src/server/run.py` 变 15 行转发器 | `test_legacy_entry_delegates_to_cli` |

## 2. 结构与入口

```text
pyproject.toml                 # 元数据 + 依赖组 + console script + setuptools 配置
src/xmod_aae/__init__.py       # 只暴露 __version__ 与惰性 create_app（不导入 fastapi/server）
src/xmod_aae/__main__.py       # python -m xmod_aae
src/xmod_aae/cli.py            # argparse：--host/--port/--token/--no-browser/--data-dir/--web-dist/--check/--version
src/xmod_aae/factory.py        # 组合根 create_app / configure_environment / describe_environment
src/xmod_aae/paths.py          # 包位置、源码树、静态资源解析
src/xmod_aae/web_dist/         # 生产页面打包位置（P5 正式打包时拷入 web/dist）
src/server/config.py           # get_web_dist_dir() 改为委托 xmod_aae.paths
src/server/run.py              # 旧入口 → xmod_aae.cli（参数全兼容，另加 --data-dir/--web-dist/--check）
```

依赖边界：

| 组 | 内容 | 说明 |
|---|---|---|
| 基础（`dependencies`） | fastapi、pydantic、httpx、chardet、mutagen、edge-tts、keyring、python-multipart | 导入核心、建应用、访问健康接口所需；**不含** PyQt6/pygame |
| `web` | uvicorn[standard] | 只在真正起服务时导入 |
| `desktop` | PyQt6、pygame | 过渡期桌面端，P5-06 删除 |
| `dev` | pytest | 测试 |

## 3. 静态资源解析顺序

1. `XMOD_AAE_WEB_DIST` 环境变量（`--web-dist` 会写它）；
2. 包内 `xmod_aae/web_dist/index.html`（正式安装）；
3. 源码树 `<repo>/web/dist`（可编辑/开发）。

三者同一实现（`xmod_aae.paths.web_dist_dir()`），服务端静态托管、`--check`、测试看到
同一个结果，不再各写一套相对路径。

## 4. 数据目录与自检

```powershell
.\\.venv\\Scripts\\python.exe -m xmod_aae --check --data-dir D:\\tmp\\xmod
# → JSON：package/version/packageRoot/repoRoot/dataDir/booksDir/cacheDir/dbPath/
#         webDist/webDistExists/contractVersion/contractDigest/apiRoutes
```

`--check` 不绑定端口、不跑 lifespan，所以可以在 CI 与打包脚本里当冒烟检查：
它同时证明「核心可导入」「应用可创建」「契约层在」（`apiRoutes` 用契约层
`iter_app_api_routes` 递归统计，当前 23 条）。

## 5. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/test_package_boundary.py -q
# → 7 passed
```

未执行并说明原因：

- **真实 wheel 构建 / `pip install --target`**：本机受限模式下 pip 的构建后端子进程
  管道被拦，实测 600s 超时。改用等价验证：把 `src/` 整体复制成 site 目录（`staged_site`
  fixture）跑导入与路径解析；外加静态检查 pyproject 元数据与「src 下每个真实包都被
  `packages.find.include` 覆盖」。正式构建验证留到 CI 或放宽权限后补跑。
- **无 Qt 环境的完整业务测试**：按计划属 P5-06 的验收范围，本任务只保证核心导入图
  不碰 UI。

## 6. 顺带修正（P3-01 遗留）

FastAPI 0.141 的 `include_router` 不再把子路由拍平进 `app.routes`，而是挂
`_IncludedRouter`。P3-01 的「每条 /api 路由都声明 response_model」检查因此只看到
`/api/health`、`/api/contract`、`/api/events` 三条。本轮新增
`src/server/contracts/registry.py`：

- `iter_declared_routes()`：端点模块 router 里声明了什么（断言 ≥20 条，防止检查空转）；
- `iter_app_api_routes(app)`：从 app 递归取实际挂载的 /api 路由（兼容两种形态）；
- 测试改为「声明集合 ⊆ 实际挂载集合」，并在 `--check` 里复用同一统计。

## 7. 遗留事项

| 项 | 说明 | 下一步 |
|---|---|---|
| 包搬迁未完成 | 业务代码仍是扁平 `src/<pkg>`，`src/xmod_aae/` 只是组合根 | 按 P5 的模块搬迁逐步移入，不重复维护两份 |
| wheel 构建未验证 | 受沙箱限制（见 §5） | 有 CI 或放宽权限后跑一次 `pip wheel` + 装到干净 venv |
| `ui*`/`player*` 仍进 wheel | 过渡期保留，只是不进基础依赖 | P5-06 删除 Qt 时一并移出 |
