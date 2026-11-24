# P3-07 交付报告：统一音频结果、缓存与有界预载

> 生成：2026-11-22。基线：P3-01/02/05 已落地（未提交改动）。
> 本任务只动 `src/tts_engine/**` 与 `src/server/{playback,preloader}.py`，未改 HTTP/SSE 契约，
> 因此契约产物（schema/TS）无需重新生成。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 旧预载可完成缓存但不触发新播放 | 播放会话 `_preload_token` 代次判定；旧回调无锁短路丢弃 | `test_stale_preload_token_cannot_start_playback` |
| 取消不死锁 | 取消先递增代次再 `join(timeout=1.0)`；旧回调不再抢锁 | `test_cancel_returns_without_deadlock`（阻塞合成下 stop 仍 < 4s 返回） |
| 容量变更生效 | `max_size_mb` 可运行时改，下一次 `enforce_size_limit` 立即按新上限淘汰 | `test_capacity_change_applies_on_next_enforce` |
| 不误删正在播放文件 | `mark_in_use/release` 引用计数；`clear_cache`/`enforce_size_limit` 跳过 | `test_clear_and_evict_skip_in_use`、`test_playing_file_is_marked_in_use` |
| ffmpeg 缺失仍有可播放路径 | 驱动写 `<temp>.wav` 兄弟 → 缓存按实际扩展名发布，`AudioResult.format="wav"` | `test_wav_fallback_reports_playable_result`、`test_base_driver_result_reports_failure_and_wav` |

附带修掉的两条隐性缺陷：

1. **纯浏览器变速重新合成**：旧键 `md5(driver|voice|params|text|speed)` 把播放速率算进键，
   1.0x 改 1.5x 就会重新合成整章。新键不含 speed（`test_cache_key_ignores_playback_speed`）。
2. **同句并发重复合成**：旧 `get_or_synthesize` 先查后写无锁保护，预载线程与试听同时请求
   会合成两遍。现在 per-key 锁 + 二次检查，实测 4 线程只合成一次。

## 2. 实现

```text
src/tts_engine/audio_result.py   # AudioResult + is_playable/extension_of/read_duration_ms/resolve_actual_path
src/tts_engine/cache_manager.py  # 规范键 v2 + 旧键兼容 + per-key 去重 + 临时文件原子发布
                                 # + mark_in_use/release + 淘汰跳过使用中/临时文件
src/tts_engine/drivers/base.py   # TTSDriver.synthesize_result()：路径/格式/时长/错误，异常转失败结果
src/tts_engine/preloader.py      # 用 AudioResult（时长直接来自结果）；进循环前固定窗口计划
src/server/playback.py           # _preload_token 代次 + _switch_audio 在播登记/释放
tests/test_audio_pipeline.py     # 14 条
```

### 缓存键

```text
v2（写）   md5("v2|driver_id|voice|params_json|text")     ← 32 位十六进制，不含 speed
legacy（只读） md5("driver_id|voice|params_json|text|speed:1f")
```

命中顺序：v2 主路径 → v2 `.wav` 兄弟 → legacy 主路径 → legacy `.wav` 兄弟；命中即刷新
atime（淘汰按最近使用）。新文件只写 v2 路径，旧缓存用完后可被淘汰自然清掉。

### 合成发布流程

```text
命中? → 直接返回 cached=True
否则 per-key 锁 → 二次检查命中 → 写 <final>.<token>.tmp 交给驱动
     → 校验非空（主路径，否则 .wav 兄弟）
     → os.replace 到 <key>.<实际扩展名>
     → 失败/空产物：清掉临时文件，返回 error（不留半截文件）
```

### 预载与播放

- 预载窗口 `[start, start + 1 + preload_count)` 在进入循环前拷成 `plan`，之后上层替换
  chunks 也不改变本轮目标（`test_bounded_preload_window`）。
- 每次合成后 `enforce_size_limit`，使用中的文件跳过。
- 播放会话：`_emit_play` 时 `mark_in_use(chunk.mp3_path)`，换句/停止 `release`；
  预载回调带代次 token，旧代次的 ready/failed 一律丢弃（缓存仍保留，playback 不推进）。

## 3. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/test_audio_pipeline.py \
    tests/test_cache_manager.py tests/server/test_preloader.py tests/server/test_playback.py \
    tests/server/test_playback_endpoints.py tests/test_tts_drivers.py tests/test_voice_design.py \
    tests/test_audio_converter.py -q
# → 89 passed
```

（全量套件结果见交付说明；本文件不预写未跑出的数字。）

## 4. 兼容性影响

| 位置 | 变化 | 影响 |
|---|---|---|
| `CacheManager.get_cache_key` | 键内容加 `v2` 前缀且去掉 speed | 旧缓存文件仍在 `_candidate_paths` 里，命中即用；键长度仍是 32 位十六进制（既有测试约束） |
| `CacheManager.get_or_synthesize` | 语义不变（返回路径或 None），内部换成结果版 | Qt `ChunkQueue`/旧调用方零改动 |
| `TTSDriver.synthesize` | 抽象签名未变；新增非抽象 `synthesize_result` | 现有驱动与测试替身无需修改 |
| `tts_engine.preloader.synthesize_range` | 参数未变；内部优先用结果接口，回调仍收 index | Qt 与 Web 两端共用 |
| `PlaybackSession` | 新增 `_preload_token`/`_current_audio_path`；回调多一个可选 token 参数 | 直接调用 `_on_chunk_ready(i)` 的老测试仍成立（token 缺省） |

## 5. 遗留 / 后续

| 项 | 归属 |
|---|---|
| 跨进程/多实例的合成去重（当前是进程内 per-key 锁） | 单用户单进程假设下不需要；多实例由 P3-08 的数据目录单实例锁兜底 |
| 试听（独立于正文队列）复用 AudioResult | P3-09 |
| 缓存容量变更的 UI 入口 | P4-02（服务端已即时生效） |
| ffmpeg 检测与提示（缺 ffmpeg 时给用户可见提示） | P3-07 已保证可播放；提示文案属 P4 设置页 |
