# P5-02 交付报告：删除前的无 Qt 安装验证

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-02（主责：验证；依赖 P5-01）。
> 发布候选：`xmod_aae-0.1.0-py3-none-any.whl`（sha256 `54ebc160…c445`，构建于 `bb99aa9`）。
> 验证时间 2026-11-25；环境 Windows 11 + Python 3.11.4。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 独立新环境只装正式 core/web 依赖 | 空 venv 按 `requirements/runtime.lock.txt` 装 44 个包，再装 wheel 与 pytest | 54 个包，44/44 安装成功 |
| 未安装 PyQt6 / pygame | pip 列表无两者 | `pip list` 检查 + `find_spec` |
| 不导入 Qt / pygame 也能完成 Web 流程 | venv 内 `sitecustomize` 直接阻断这两个顶层模块 | 导入即 `ModuleNotFoundError`；`--check` 与 HTTP 流程正常 |
| 核心/协议测试不被跳过性掩盖 | 全量 pytest：608 passed，0 failed | 与本地 617 的差额全部来自 Qt 专属用例（见 §4） |
| 正式包导入链不进入桌面模块 | `create_app()` 后 `sys.modules` 无 `ui`/`player`/`PyQt6`/`pygame` | 探针输出 `{"bad": []}` |

结论：P5-02 完成。无 Qt 环境可以安装、启动并走通「导入书籍 → 章节 → 删除」的 Web 生产流程，
Qt 只剩「仓库里还留着源码与 9 条专属用例」，不影响 Web 业务。

## 2. 环境与安装

- venv 位置：系统临时目录（`%TEMP%\xmod-aae-noqt-venv-*`），产物与报告留在 `dist/no-qt/`。
  原因：工作区目录带 Low 完整性标签，在工作区里新建的 `python.exe` 会以 Low 运行，连 `%TEMP%` 都写不了，
  SQLite 因此报 `unable to open database file`；把 venv 放到 Medium 的临时目录只影响验证环境，不改产品。
- 安装顺序：44 个锁定依赖（逐个 `pip install --no-deps`）→ wheel（`--no-deps`）→ `pytest 9.1.1` + `wheel` + `setuptools>=68`。
- 依赖检查：`pip list` 共 54 个包，不含 `PyQt6`、`PyQt6-Qt6`、`PyQt6_sip`、`pygame`。

## 3. Qt 阻断方式

venv 的 `site-packages/sitecustomize.py` 安装一个 meta_path finder：
任何进程 `import PyQt6` 或 `import pygame` 都抛 `ModuleNotFoundError`。这不是「碰巧没装」，
而是「装了也不许用」——比只检查 pip 列表更能证明导入链干净。

实测：`python -c "import pygame"` 与 `import PyQt6` 均失败（`no-qt verification blocked`）。

## 4. 测试结果

```text
608 passed, 2 skipped, 1 warning in 212.42s
```

- 0 failed；2 skipped 分别是：`tests/server/test_reader_service.py` 的 GUI 输出一致性用例（`importorskip("ui.main_window")`），
  以及 `tests/test_playback_controller.py` 的模块级跳过（无 pygame/Qt）。
- Qt 专属的 `test_playback_controller.py` 共 8 条用例不执行；该文件已加 `pytest.importorskip`，
  在无 Qt 环境是 skip 而不是收集错误，P5-06 删除 Qt 时随之退役。
- 与本地全量 617 passed 的差额：8 条 Qt 播放器用例 + 1 条 GUI 对比用例。其余核心/协议/服务/播放协议用例全部执行并通过。

## 5. 导入链与桌面模块

```python
from xmod_aae.factory import create_app
app = create_app()
# sys.modules 顶层的 {ui, player, PyQt6, pygame} 交集 → []
```

`server`、`services`、`xmod_aae` 均不导入 `ui` / `player`（P3-02 的边界测试继续通过）。

## 6. Web 生产流程（安装形态，HTTP 级）

用 venv 里的 console script 起服务（`xmod-aae --no-browser --port <free> --token <t> --data-dir <tmp>`），
然后按真实接口走一遍：

| 步骤 | 结果 |
|---|---|
| `GET /` | 200；416 字节，与 wheel 内 `index.html` 逐字节一致 |
| `GET /api/contract` | 200；版本 1、摘要 `bd288d5a5b9b8019`、组 `catalog/analysis/playback/settings/events` |
| `GET /api/health` | 200 |
| `POST /api/books/import`（`web/e2e/fixtures/sample_book.txt`） | 200，返回书籍 DTO |
| `GET /api/books/{id}/chapters` | 200，3 章 |
| `GET /api/books/{id}/chapters/0` | 200，4 段 |
| `GET /api/books` | 200，包含新导入的书 |
| `DELETE /api/books/{id}` | 200 |
| `GET /api/books`（无 token） | 401 |

分析/播放需要真实 LLM/TTS，本任务不覆盖（属 P5-05 的真实集成门槛）。

## 7. 顺带修正：把通用排序迁出 Qt 模块

- `sort_characters` 原先定义在 `src/ui/character_panel.py`，测试 `test_character_sort.py` 因此依赖 PyQt6。
  本轮把它迁到 `src/services/character_sort.py`（纯数据逻辑），Qt 面板改为导入；`speaker_assign_dialog` 无需改动。
- `tests/test_character_sort.py` 改为从核心模块导入：无 Qt 环境也能验证「旁白/主角置顶」这条产品规则。
- 这是 P5-05「核对 Qt 测试中的通用行为已迁到核心」的前置动作，不删除任何 Qt 代码。

## 8. 未执行

- 真实浏览器（Chromium）流程与真实 LLM/Edge/MiMo：属 P5-05 的 G5-pre 门槛。
- Qt 桌面端的完整业务流程：旧源码保留在仓库，按计划不算本项失败；删除与退役留 P5-06。
- 正式用户库迁移：属 P5-08。

## 9. 复核命令

```powershell
.venv\Scripts\python.exe scripts\p5\verify_no_qt.py --out dist\no-qt
# 结果：dist/no-qt/no-qt-report.json（checks 全 true）
```
