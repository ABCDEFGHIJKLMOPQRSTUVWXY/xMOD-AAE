# P3-03 交付报告：书籍、章节视图与阅读位置服务

> 生成：2026-11-22。基线：P3-01/02/05/06/07 已落地；P2 全部完成（HEAD `47255f5`）。
> 契约口径：`REFACTOR_CONTRACTS.md` §1（修订标识）、§2（坐标）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 桌面过渡调用与 Web 一致 | `services/reading_adapter.open_book_for_ui()` 与 Web 端点共用同一 `ReaderService` | `test_desktop_adapter_matches_web_view` |
| 修订不匹配可见 | `Book` DTO 带 `revisionId/revisionKind/sourceMissing`；`ChapterListResponse`/`ChapterView` 带 `revisionId/revisionKind` | `test_dto_exposes_reading_revision`、`test_chapter_list_exposes_revision` |
| 读取不重解析全书 | P2-03 的规范修订读路径（只查本章 + 按修订文本切片）由 ReaderService 统一走 | `tests/server/test_reader_service.py`（P2-03 既有用例）+ golden |
| 删除遇任务按约定停止/拒绝 | 分析在跑（同书）→ 409 `conflict`；播放该书 → 先 `session.stop()` 再删 | `test_delete_refuses_when_analysis_running`、`test_delete_stops_playback_first` |

## 2. 结构变化

```text
src/services/book_service.py     # 新：BookService（列表/详情/导入/进度/删除 + DTO）
src/services/reading_adapter.py  # 新：桌面过渡适配（用 ReaderService 的同一份读侧）
src/server/deps.py               # 新：get_book_service() 工厂（路由唯一依赖入口）
src/server/reader_service.py     # + build_chapter_list()；视图/列表带读侧修订字段
src/server/endpoints/books.py    # 重写：只做参数与错误映射
src/server/endpoints/chapters.py # 重写：DTO 由 BookService 产出
src/server/contracts/models_catalog.py  # Book/ChapterListResponse/ChapterView 增字段
docs/contracts/fixtures/chapter_view.v1.json  # + revisionId/revisionKind
tests/fixtures/golden/chapter_views.json      # 重新录制（多了两个字段）
tests/server/test_book_service.py             # 10 条
```

### DTO 形状（只增字段，不升契约版本）

```text
Book:                + revisionId, revisionKind, sourceMissing
ChapterListResponse:  + revisionId, revisionKind
ChapterView:          + revisionId, revisionKind
```

`revisionKind` 取 `reader.get_reading_revision()` 的结果（`canonical` / `legacy`），
`revisionId` 缺失时回落到 `books.current_revision_id`（P1-02 的 legacy 修订）。
`sourceMissing` 只表达「原 TXT 是否还在」：规范修订的书不依赖原文，但状态仍要可见。

## 3. 行为变化

1. **删除互斥**：以前删除只停播放，不看分析任务。现在同书分析在跑时返回 409
   `{"code":"conflict"}`，不会删掉正在被分析的书；播放该书时用公共 `stop()`（不再直接
   摸 `session._lock`/`book_id` 以外的内部字段）。
2. **路由减负**：`books.py` 不再自己拼 DTO、不再自己删文件、不再 import 播放会话内部；
   `chapters.py` 不再拼章节列表 dict。新增书籍域能力改一处即可。
3. **修订可见**：前端首次能用 `revisionChanged` 语义显示「结果基于旧修订」。字段只是
   新增，旧客户端忽略即可。
4. **导入错误口径**：后缀/空文件 → 400；写入失败 → 500；重复 → 409（原先分散在路由里）。

## 4. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_book_service.py -q      # → 10 passed
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_reader_service.py \
    tests/server/test_api_endpoints.py tests/test_contracts.py -q                  # → 26 passed
python scripts/gen_web_contract.py --check                                        # → 一致
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json          # → exit 0
```

## 5. 遗留

| 项 | 说明 | 归属 |
|---|---|---|
| Qt `_open_book` 仍保留自己的解析/展示流水线 | 适配器 `open_book_for_ui()` 已就绪并与 Web 一致；Qt 的展示层（`_build_display_from_segments`）与 reader_view 绑定，整体替换属 P5 退役范围 | P5-06 |
| 章节视图缓存 | 当前每次请求都从修订表重建（只查本章，成本可接受）；高频切章再做缓存，缓存键就是 `revisionId + chapterIndex` | 后续按测量决定 |
| 删除时的文件占用 | 音频文件被占用的极端情况沿用旧行为（OSError 忽略），不影响删库 | 无 |
