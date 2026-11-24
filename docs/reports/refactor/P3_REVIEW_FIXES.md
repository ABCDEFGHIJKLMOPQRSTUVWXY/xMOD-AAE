# P3 复核修正：审查记录问题清单

> 基线：P3-01…P3-09 工作树（未提交）。来源：上一次会话「检查当前进度并审查代码」的审查记录：
> 3 个中等缺陷（M1 续章事件顺序 / M2 started ACK 越界 / M3 服务层直改会话私有状态）、
> 5 个低危（L1–L5）与 1 条测试放宽建议。本轮按记录逐条修复并补回归测试。

## 1. 结论

| # | 原问题 | 修复 | 回归测试 |
|---|---|---|---|
| M1 | 续章加载失败仍先发 `chapter_finished`，与 `playback_finished` 同时出现 | 章末事件移到下一章装载成功之后；读不到/空章只发 `playback_finished` | `test_loader_failure_falls_back_to_book_end`、`test_loader_empty_chapter_falls_back_to_book_end`、`test_chapter_auto_advances_once` |
| M2 | `started` ACK 不校验 index 边界，`started(999)` 会改写当前句并写入 `books.position` | 校验 `0 <= index < len(chunks)`；带票时还要求 `index == pending["index"]` | `test_started_ack_out_of_range_is_rejected`、`test_started_ack_must_match_pending_index`、`test_legacy_started_ack_rejects_out_of_range`、`test_started_ack_persists_position_via_public_store_binding` |
| M3 | 服务层直接改会话私有状态（`_store`、`_lock/stop_locked`、`book_id/chunks`） | 新增 `bind_store()`/`is_loaded()`/`unload()` 公共入口，`configure()` 加锁；4 条业务路径全部改走公共入口 | `test_unload_clears_loaded_state_and_invalidates_ack`、`test_delete_stops_playback_first`、`test_apply_results_unloads_loaded_playback` |
| L1 | `chapters_changed` 实发 `chapterIndex`，契约只声明 `bookId` | 新增 `ChaptersChangedEvent{bookId, chapterIndex?}` 并重新生成 schema/TS | `tests/test_contracts.py`（产物一致性） |
| L2 | `_key_locks` 每句一把、永不回收 | per-key 锁改引用计数，归零即从表中移除 | `test_key_locks_are_reclaimed_after_synthesis`、`test_key_lock_is_reclaimed_when_synthesis_raises` |
| L3 | 缓存目录被外部删除时 `os.listdir` 抛 `FileNotFoundError` | 统一走 `_cache_entries()`，目录缺失视为空 | `test_cache_operations_tolerate_deleted_directory` |
| L4 | 静态回退用字符串前缀判断，`web/dist_evil` 可穿过 | 改为 `Path.relative_to(dist_root)` 分量判断 | `test_spa_fallback_rejects_sibling_directory` |
| L5 | `mode="new"` 先建角色后写归属失败留孤儿；`import_txt` 登记失败留孤儿文件 | 建角色前先校验分段存在；登记失败清理已落盘文件 | `test_assign_new_to_unknown_segment_leaves_no_character`、`test_import_txt_cleans_file_when_registration_fails` |
| T1 | `_subset` 把事件断言放宽为子集，多余字段不会被抓 | 改为 `_event`：字段集必须精确等于信封 + 期望字段 + 声明的动态字段 | `tests/server/test_playback.py` 5 处调用 |

## 2. 逐条说明

### M1 续章失败双重收尾

`src/server/playback.py`：`_on_playback_complete_locked()` 先把 `chapter_finished` 发出去，再尝试加载下一章；
加载失败只补一条 `playback_finished`，前端会先收章末、再收书末。

```python
# 修改前
if self._can_advance_chapter():
    self._emit("chapter_finished", None)
    if self._advance_to_next_chapter_locked():
        return
self.stop_locked()
self._emit("playback_finished", None)

# 修改后
if self._can_advance_chapter() and self._advance_to_next_chapter_locked():
    return
self.stop_locked()
self._emit("playback_finished", None)
```

`_advance_to_next_chapter_locked()` 在 loader 返回的 chunks 非空后才发 `chapter_finished`，再 `stop_locked()`
换章；成功续章的事件顺序变为 `chapter_finished → stop → state_changed → chapters_changed → … → play`。

### M2 started ACK 越界

`src/server/playback.py` 的 `apply_ack()` 的 `started` 分支新增两道校验：

```python
if not (0 <= index < len(self.chunks)):
    return self._ack_result(False, "invalid_index")
if ticket and (self._pending or {}).get("index") != index:
    return self._ack_result(False, "stale_instruction")
```

越界拒绝对无票据的过渡期客户端同样生效；只有票据相符且 index 与待确认指令一致才推进，
因此不会再把 `books.position` 写成越界值、也不会让随后的 `ended(999)` 触发章末。

### M3 会话私有状态

`PlaybackSession` 新增三个公共入口：`bind_store(store)`（进度存储）、`is_loaded(book_id)`（装载判定）、
`unload()`（停播 + 取消预载 + 清空装载状态并作废旧票据）；`configure()` 改为持锁写配置。
4 条业务路径全部改走公共入口：

- `src/server/deps.py`：`_store` 直写 → `bind_store()`；
- `src/services/settings_service.py`：`with session._lock: stop_locked()` → `session.stop()`；
- `src/services/book_service.py`：删书时 `stop()+book_id/chunks` 直写 → `is_loaded()` + `unload()`；
- `src/server/analysis_jobs.py`：分析完成清空会话（审查记录未列出的第 4 处）→ `is_loaded()` + `unload()`。

### L1–L5

- **L1**：`src/server/contracts/events.py` 新增 `ChaptersChangedEvent`（`bookId` + 可选 `chapterIndex`），
  `chapters_changed` 改用它；`scripts/gen_web_contract.py` 重新生成 `docs/contracts/schema/contract.v1.json`
  与 `web/src/api/contract.gen.ts`（digest 由 `2a2cedb50819bdbf` 变为 `64da84d85a5ccf69`，契约版本仍为 1）。
- **L2**：`src/tts_engine/cache_manager.py` 的 `_key_locks` 改为 `_KeyLock`（锁 + 引用计数），
  `_key_lock()` 从返回锁改为上下文管理器，最后一个使用者退出时移除条目。
- **L3**：同文件新增 `_cache_entries()`，`clear_cache()/get_cache_size_mb()/enforce_size_limit()` 统一使用，
  目录被外部删除时按空目录处理。
- **L4**：`src/server/app.py` 的 SPA 回退先用 `Path.resolve()` 归一化，再 `target.relative_to(dist_root)`；
  兄弟目录 `dist_evil` 不再因字符串前缀被当成 dist 内文件。
- **L5**：`src/services/character_voice_service.py` 的 `mode="new"` 在 `get_or_create_character()` 之前校验
  `repo.resolve_segment()`；`src/services/book_service.py` 的 `import_txt()` 在 `add_book()` 返回 False 或抛错时
  删除刚写入的书籍文件。

## 3. 验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# 594 passed, 1 warning in 206.26s（基线 580；新增 14 条回归）

.\.venv\Scripts\python.exe scripts\gen_web_contract.py --check
# 契约产物一致（version=1 digest=64da84d85a5ccf69）

cd web; .\node_modules\.bin\vue-tsc.cmd --noEmit -p tsconfig.app.json
# TSC_EXIT=0

cd web; .\node_modules\.bin\vitest.cmd run
# 17 passed
```

## 4. 边界

- 未执行真实 LLM / Edge / MiMo 冒烟与真实浏览器播放：无凭据、无界面，仍属集成门槛，不能算通过。
- 未提交：P3 改动仍在工作树；计划 §1.1 的「任务完成时追加实现提交」尚未执行。
- 审查记录称 M3 有 3 处，本轮全量搜索发现第 4 处（分析完成清空会话），已一并修复。
