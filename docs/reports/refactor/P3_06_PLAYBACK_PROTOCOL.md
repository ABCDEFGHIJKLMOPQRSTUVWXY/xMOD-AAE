# P3-06 交付报告：播放协调器与防陈旧协议

> 生成：2026-11-22。基线：P3-01/02/05/07 已落地（未提交改动）。
> 契约口径见 `docs/contracts/REFACTOR_CONTRACTS.md` §6（含本轮落地表）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| A 书第 0 句切到 B 书后旧 ACK 无效 | 切书 = 新 `sessionId` + 新 `generation`；旧票据 `applied=false` | `test_stale_ack_after_switch_is_ignored` |
| 重复结束不跳两句 | 结束 ACK 消费掉待确认指令，同票据再来 → `stale_instruction` | `test_duplicate_end_ack_does_not_skip` |
| 暂停/停止/seek 状态明确 | `stop/seek/next/prev/load` 均开新代次并清空待确认指令 | `test_seek_and_stop_bump_generation` |
| 非活动标签页无权推进正文 | `X-Client-Id` 认领 + 409 `conflict`；`POST /playback/takeover` 显式接管 | `test_non_active_tab_cannot_advance`（端点级） |
| 快照/事件带单调版本 | 带数据的事件多 `sessionId/generation/version`，`version` 严格递增 | `test_versions_are_monotonic` |

## 2. 协议形状

```text
play 事件 data  = { sessionId, generation, version, playRequestId, audioChunkId,
                    index, url, rate }
其它带数据事件   = 原有字段 + { sessionId, generation, version }
无数据事件       = pause / resume / stop / playback_finished / settings_changed（保持 null）
快照             = 原有字段 + { sessionId, generation, version, activeClientId,
                    pendingPlayRequestId }
ACK 请求         = { index, message? , sessionId?, generation?, playRequestId?, audioChunkId? }
ACK 返回         = { ok, applied, reason, version }
```

`audioChunkId` 直接复用 P3-07 的规范缓存键（`v2|driver|voice|params|text` 的 md5），
所以「同一句的音频」在缓存层与协议层是同一个标识。

## 3. ACK 判定表

| 情形 | 判定 | 结果 |
|---|---|---|
| 票据与当前待确认指令完全一致 | 接受 | 执行并返回 `applied=true` |
| 票据任一标识不匹配（含伪造 playRequestId） | 拒绝 | `applied=false, reason=stale_instruction` |
| 同票据重复 `ended` | 拒绝 | 幂等，不再推进（第二条不起新句） |
| 无票据（旧客户端） | 过渡窗口内按旧语义 | `applied=true`；窗口关闭后 `legacy_ack_rejected` |
| 无票据重复 `ended` | 旧语义也可重入保护 | 第二次 `applied=false, reason=stale_index` |
| `started` index 越界（无票据同样拒绝） | 拒绝 | `applied=false, reason=invalid_index`，不写进度 |
| 带票 `started` index 与待确认指令不一致 | 拒绝 | `applied=false, reason=stale_instruction` |
| 非活动客户端 | 拒绝（HTTP 409 `conflict`） | 需先 `takeover` |

## 4. 实现位置

```text
src/server/playback.py
  + session_id / generation / version / active_client_id / _pending
  + _emit()      统一出口：递增 version，给带数据事件注入信封
  + _bump_generation()   load/next/prev/seek/stop 触发
  + claim_client / client_allowed  单活动标签页
  + _audio_chunk_id()   规范缓存键 → audioChunkId
  + _emit_play()        生成 playRequestId 并登记待确认指令
  + apply_ack()/_ticket_matches()/_ack_result()   票据校验与幂等
src/server/endpoints/playback.py
  + X-Client-Id 解析、_claim() 守卫（load/play/seek/next/prev）
  + ack 端点返回 AckResult（applied/reason/version）
  + POST /api/playback/takeover
src/server/contracts/{models_playback,events,document}.py
  + PlaybackEventEnvelope、AckResult、TakeoverBody；四标识与信封入契约
web/src/api/client.ts        + X-Client-Id（localStorage 持久化）
web/src/stores/player.ts     + pending 票据；ACK 回传四标识；快照新字段
tests/server/test_playback_protocol.py   12 条（会话级 + 端点级）
docs/contracts/fixtures/playback_instruction.v1.json  草案转正
```

## 5. 兼容与过渡

- **不升 `CONTRACT_VERSION`**：新增字段/新端点，没有删改既有字段。旧客户端的 ACK 不带票据，
  在 `LEGACY_CLIENTS_ALLOWED=True` 期间按旧语义受理；P5-06 删除 Qt 时置 False，
  此后无票据 ACK 一律 `applied=false, reason=legacy_ack_rejected`。
- 旧前端不发送 `X-Client-Id`：`client_allowed` 对空身份返回 True（单标签页假设），
  因此升级期间不会把老页面锁死；新前端自动带身份，多标签页行为才生效。
- `PlaybackSession.ack_chunk_started/ended/audio_error` 签名保持不变（内部转 `apply_ack`），
  既有 Qt 侧与测试调用零改动。

## 6. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_playback_protocol.py \
    tests/server/test_playback.py tests/server/test_playback_endpoints.py \
    tests/test_audio_pipeline.py tests/test_contracts.py -q
# → 75 passed
.\\.venv\\Scripts\\python.exe scripts/gen_web_contract.py --check
# → 产物一致（模型已变，产物已重新生成）
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json
# → exit 0
```

## 7. 未纳入

| 项 | 归属 |
|---|---|
| 播放计划失效的消费（重建同章队列） | P3-08 |
| 跨章连续播放、恢复位置、试听 | P3-09 |
| 多标签页的界面提示（「另一标签页正在播放，点此接管」） | P4-01 / P4-05 |
| 逐事件条件重放（断线补发） | 本轮只做「快照 + 丢弃旧 version」，补发不在范围 |
