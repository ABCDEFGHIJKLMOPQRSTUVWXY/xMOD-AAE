# P3-09 交付报告：跨章连续播放、恢复位置与独立试听

> 生成：2026-11-22。P3 阶段最后一项；基线：P3-01…P3-08 已落地（未提交改动）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 最后一句只触发一次下一章 | 章末自动续播；重复/旧票据结束 ACK 被 P3-06 票据挡住 | `test_chapter_auto_advances_once` |
| 书末正常结束 | 书末（或下一章读不到/空章）只发 `playback_finished`，不发 `chapter_finished` | `test_book_end_finishes_without_chapter_event`、`test_loader_failure_falls_back_to_book_end` |
| 恢复已确认起播位置 | `load_chapter(start_index=...)` + 端点读 `books.position` 的 chunk 分量，越界钳制 | `test_load_resumes_stored_chunk`、`test_resume_position_is_clamped` |
| 试听与正文占用/暂停策略明确 | 试听独立：不装载正文、不认领控制权、不改进度；同键与正文共用缓存文件 | `test_preview_reuses_cache_without_touching_playback` |
| 试听错误不误报正文失败 | 试听失败只回 `provider_unavailable`，会话 `error` 保持空 | `test_preview_errors_are_isolated` |

## 2. 实现

```text
src/server/playback.py            # total_chapters / start_index / advance_chapter
                                  # _on_playback_complete_locked → 章末续播或书末收尾
                                  # 新事件 chapter_finished（null）
src/server/contracts/events.py    # 注册 chapter_finished（第 19 个事件）
src/server/deps.py                # configure(..., advance_chapter=ReaderService.build_chapter_view)
src/server/endpoints/playback.py  # load 传 start_index/totalChapters
                                  # POST /api/audio/preview、GET /api/audio/cache/{chunkId}
src/server/contracts/models_playback.py  # AudioPreviewBody / AudioPreviewResult
tests/server/test_playback_continuity.py # 8 条
```

### 续播状态机

```text
末句 ack(ended, 票据匹配)
  ├─ chapter_index + 1 < total_chapters
  │    ├─ 加载下一章成功 → chapter_finished → stop_locked（新代次）
  │    │   → 换 chunks/title → chapters_changed{bookId, chapterIndex} → play(0)
  │    └─ 加载失败/空 chunks → 不发 chapter_finished，直接书末收尾
  └─ 已是最后一章 → stop_locked → playback_finished
```

### 试听

```text
POST /api/audio/preview {text, voiceId, driver?, voiceParams?}
  → CacheManager.get_or_synthesize_result（P3-07 规范键 + 去重 + 原子发布）
  → {chunkId, url: /api/audio/cache/<32hex>, format, durationMs, cached}
GET /api/audio/cache/<32hex>  → 文件（mp3/wav）或 404 {pending:true}
```

策略：试听**不暂停**正文、不认领播放控制权、不写 `books.position`；同一句话命中缓存时
与正文共用同一文件，P3-07 的 `mark_in_use` 保证它不被淘汰。

## 3. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_playback_continuity.py \
    tests/server/test_playback_protocol.py tests/test_contracts.py -q     # → 39 passed
python scripts/gen_web_contract.py --check                                # → 一致
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json    # → exit 0
```

## 4. 遗留

| 项 | 归属 |
|---|---|
| 前端跟随续章刷新章节视图（`chapters_changed` 已带 `chapterIndex`，P4-01 接线） | P4-01 |
| 试听按钮与占用提示 UI | P4-05 |
| 跨章自动续播的可选开关（当前始终续播） | P4-02（若产品需要） |
