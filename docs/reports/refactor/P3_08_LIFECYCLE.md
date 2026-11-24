# P3-08 交付报告：配置/分析变化、播放失效与应用生命周期

> 生成：2026-11-22。基线：P3-01/02/03/04/05/06/07 已落地（未提交改动）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 同章改声音后重播使用新参数 | 唯一失效入口 `deps.invalidate_playback_plan()`：停播 → 按新参数重建同章 chunk → 停在同一句；设置与角色服务都接它 | `test_invalidate_plan_rebuilds_same_chapter`、`test_deps_invalidate_uses_reader_service` |
| 配置/视图版本一致 | 失效即开新 `generation` 并清空待确认指令，快照/事件版本单调 | `test_invalidate_plan_rebuilds_same_chapter`（代次断言）、P3-06 的 `test_versions_are_monotonic` |
| 旧任务事件不影响新任务 | 任务事件带 `jobId`（P1-05 起）；前端只丢弃**旧任务的终态**事件 | `test_job_events_carry_job_id`、`web/src/stores/analysis.ts`（类型检查通过） |
| 启动失败可恢复 | `InstanceLock`：同数据目录第二次启动立即失败并给出原因；锁随进程退出自动释放 | `test_instance_lock_blocks_second_holder` |
| 退出中断可恢复 | lifespan 退出：`manager.shutdown(5s)` → 取消 + 有界等待 → 未退则任务标 `interrupted`（保留在库，可继续）→ 停播 → 关连接 | `test_manager_shutdown_marks_interrupted`、`test_shutdown_deps_is_idempotent` |
| 默认仍是本地鉴权服务 | `cli.build_config()` 默认 `127.0.0.1` + 随机一次性 token | `test_default_config_is_local_and_authenticated` |

## 2. 实现

```text
src/server/lifecycle.py          # 新：InstanceLock（Windows msvcrt / POSIX fcntl 建议锁）
src/server/playback.py           # + invalidate_plan(rebuild, reason)：停播→重建→停同句
src/server/deps.py               # + invalidate_playback_plan() / shutdown_deps()；服务工厂接线
src/services/settings_service.py # 驱动/旁白变更 → 发意图 + 调用失效
src/services/character_voice_service.py # 改音色/自动配音/人工归属 → 调用失效
src/server/analysis_jobs.py      # + shutdown(timeout)：取消→有界等待→标 interrupted
src/server/app.py                # lifespan：单实例锁 + 有序关闭
src/xmod_aae/cli.py              # build_config() 抽出（可测的本地鉴权默认值）
web/src/stores/analysis.ts       # 旧任务终态事件按 jobId 丢弃
tests/server/test_lifecycle.py   # 8 条
```

### 失效链路

```text
设置：tts_driver / narrator_* 变化 ─┐
角色：update_voice / auto_assign  ─┼─▶ deps.invalidate_playback_plan(reason)
人工：assign_speaker（音色映射变化）┘        │
                                             ├─ PlaybackSession.stop_locked()（释放音频/取消预载/新代次）
                                             └─ rebuild → ReaderService.build_chapter_view → 新 chunk 列表
```

失效失败（重建异常）不会回滚已经保存的设置/角色数据，只在返回值里带 `error`——
保存成功与计划重建是两件事，边界写清楚。

## 3. 生命周期

```text
lifespan 启动：默认数据目录 → InstanceLock.acquire()（显式 db_path 注入时跳过）
              → init_deps()
lifespan 关闭：manager.shutdown(5s) → 未退出标 interrupted
              → shutdown_deps()（停播 + 关仓库/库连接）→ lock.release()
```

## 4. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_lifecycle.py -q             # → 8 passed
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_lifecycle.py \
    tests/server/test_playback*.py tests/test_settings_service.py \
    tests/server/test_character_voice_service.py tests/server/test_book_service.py \
    tests/server/test_api_endpoints.py tests/test_contracts.py -q                    # → 116 passed
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json              # → exit 0
```

## 5. 遗留

| 项 | 归属 |
|---|---|
| 失效后的前端提示（“声音已变化，已重建本章”） | P4-01 |
| 多实例锁的运维提示文案（哪个进程持有） | P4-02（启动失败页） |
| 分析完成回调里的自动配音改为调用 `auto_assign_missing` | 已完成（服务已可复用），回调改造放入 P4-04 |
