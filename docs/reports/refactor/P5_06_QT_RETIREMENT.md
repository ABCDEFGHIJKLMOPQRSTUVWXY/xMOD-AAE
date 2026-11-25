# P5-06 交付报告：删除 Qt 运行时路径

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-06（主责：后端；依赖：P5-05）。
> 执行时间 2026-11-25。前置：G5-pre 通过（`QT_RETIREMENT_GATE.md`）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 活动代码、打包、脚本无 Qt 运行时引用 | `src/ui`、`src/player`、`src/main.py` 全删；`pyproject` 去掉 `ui*`/`player*` 与 desktop extra；`requirements.txt` 去掉 PyQt6/pygame | 全仓 grep 无 `from ui.`/`from player.`/`PyQt6`/`pygame`（仅历史文档提及）；wheel 104 条目、无 `ui/`/`player/`/`main.py`/PyQt |
| 没有顺手删除用户数据或仍被调用的迁移逻辑 | 只删 Qt 入口与已替代兼容层；`storage/migrations.py`、v1→v11 迁移、旧库读取逻辑全部保留 | `tests/test_migrations*.py`、`tests/test_rollback.py` 全绿 |
| 旧客户端不能再走过渡窗口 | `LEGACY_CLIENTS_ALLOWED = False`；缺票 ACK 一律 `legacy_ack_rejected`；版本守卫对业务端点严格 409 | `tests/server/test_playback_protocol.py`、`tests/test_contracts.py` 更新后全绿 |

## 2. 删除清单

| 对象 | 原因 |
|---|---|
| `src/ui/**`（9 个文件） | Qt 桌面界面，Web 已替代 |
| `src/player/**`（4 个文件） | Qt/pygame 播放器与控制器，服务端 `PlaybackSession` 已替代 |
| `src/main.py` | Qt 入口（pygame.mixer 初始化） |
| `src/server/run.py` | 旧入口适配（`python -m src.server.run`），正式入口是 `xmod_aae.cli` |
| `src/server/bootstrap.py` | `sys.path` 补丁，只被旧入口使用 |
| `src/services/reading_adapter.py` | Qt 读侧适配器，docstring 明示 P5 退役 |
| `tests/test_playback_controller.py` | Qt 控制器用例，语义已由 `test_playback.py` 覆盖 |
| `tests/server/test_book_service.py::test_desktop_adapter_matches_web_view` | 依赖 Qt 适配器 |
| `tests/test_package_boundary.py::test_legacy_entry_delegates_to_cli` | 旧入口已删 |
| `PlaybackSession.ack_chunk_started/ended/audio_error` | 无票据的兼容包装，随过渡窗口关闭删除 |

## 3. 兼容代码处置

- `server/contracts/version.py`：`LEGACY_CLIENTS_ALLOWED = False`；文档改为「缺省即拒绝」。
- `server/playback.py::apply_ack`：缺票直接 `legacy_ack_rejected`，不再回退旧语义；
  票据齐全时仍严格校验 sessionId/generation/playRequestId/audioChunkId 与待确认 index。
- 版本守卫：`/api/health` 与 `/api/contract` 保留豁免（启动探针、版本协商），其余 `/api/*` 缺头/不匹配一律 409。
- 测试侧：`tests/conftest.py` 增加 `default_contract_header`，让 TestClient 默认携带 `X-Contract-Version`（模拟真实 Web 页面）；
  需要测不匹配的用例显式覆盖。

## 4. 证据

- 全量回归：**614 passed, 1 skipped**（删除 8 条 Qt 控制器用例、1 条适配器用例、1 条旧入口用例，新增/改写票据与守卫用例）。
- 构建：`scripts/p5/build_release.py` → `dist/release/artifacts/xmod_aae-0.1.0-py3-none-any.whl`
  - 104 个条目，`ui/`、`player/`、`main.py`、`PyQt6` 条目均为 0；`xmod_aae/web_dist/` 已打包；
  - sha256 `8892dfa88c00336d6b6e322f22547af022a38531760aae316b894b8da32c1edb`，323,126 B。
- 依赖锁：`requirements/runtime.lock.txt` 仍 44 个包（edge-tts 7.3.1），无 PyQt6/pygame。

## 5. 未做 / 留给 P5-07

- README、`docs/MODULES.md`、`docs/RELEASE.md` 中仍提到 Qt 桌面入口（历史说明），属 P5-07 文档收敛。
- 安装形态复验（无 Qt venv + wheel 安装 + 启停 + HTTP 全流程）由 P5-07 的 G5-post 统一执行。

## 6. 复核命令

```powershell
git grep -n "PyQt6\|pygame\|from ui\.\|from player\." -- src scripts pyproject.toml requirements.txt
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\p5\build_release.py --out dist\release --web-dist web\dist
```
