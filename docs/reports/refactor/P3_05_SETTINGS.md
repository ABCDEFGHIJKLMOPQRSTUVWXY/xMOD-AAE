# P3-05 交付报告：设置校验、密钥语义与运行时副作用

> 生成：2026-11-22。基线：P3-01/P3-02 已落地（未提交改动）。
> 契约口径见 `docs/contracts/REFACTOR_CONTRACTS.md` §8（本条已按其实现并回填文档）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 普通保存不误清密钥 | 密钥三态：未出现=retain、非空=set、空/null=clear | `test_patch_retains_untouched_secret` |
| GET 不返回明文 | `masked()` 只回空串 + `has_*` 布尔 | `test_get_never_echoes_plaintext` |
| 无效配置不部分保存 | 先整包校验再写；任一键非法 → 400 `invalid_request`，零写入 | `test_invalid_patch_writes_nothing`、`test_unknown_key_rejected` |
| 跨系统不伪称原子 | 凭据失败 → 回滚本轮普通设置、逐键 `rejected`、不广播 `settings_changed` | `test_secret_failure_rolls_back_and_reports` |
| 缓存上限即时应用 | 写库后立刻 `cache_manager.max_size_mb = N` + `enforce_size_limit()` | `test_cache_limit_applied_immediately` |
| 驱动变化发布计划失效意图 | 发布 SSE `playback_plan_invalidated {reason, keys}` | `test_playback_keys_publish_plan_invalidation` |
| LLM 配置只影响新任务 | 变更后重建 `deps.analysis_service`；在跑任务持旧实例 | `test_llm_change_rebuilds_service_for_next_task` |

## 2. 实现

```text
src/services/settings_service.py   # 白名单 / 校验 / patch / 密钥三态 / 副作用 / 回滚
src/server/endpoints/settings.py   # 只转发：GET→masked()，PUT→apply()
src/server/contracts/models_settings.py  # SettingsBody（值可为 str/int/float/null）、
                                         # RejectedSetting、SettingsPatchResult
src/server/contracts/models_playback.py  # PlaybackPlanInvalidatedEvent
src/server/contracts/events.py           # + playback_plan_invalidated（第 18 个事件）
tests/test_settings_service.py           # 13 条服务级用例
tests/server/test_api_endpoints.py       # PUT/GET 形状随新契约更新
docs/contracts/fixtures/settings_patch.v1.json  # 由草案转正，纳入契约校验
```

### 白名单（写入范围）

| 类别 | 键 | 规则 |
|---|---|---|
| 整数 | `cache_size_limit_mb`(64..1_048_576)、`chunk_target_size`/`chunk_min_size`/`chunk_max_size`/`overlap_size`/`budget_tokens`/`active_character_limit` | 范围内整数，布尔值拒绝 |
| 浮点 | `default_speed`(0.25..3.0)、`confidence_threshold`(0..1)、`token_per_char`(0.1..10) | 范围内数字 |
| 枚举 | `llm_mode` = `ollama`/`cloud` | 大小写敏感 |
| 文本 | `llm_endpoint`（http(s)）、`llm_model`、`narrator_voice`、`ffmpeg_path` | 去空白 |
| 驱动 | `tts_driver`、`narrator_driver` | 必须是已注册驱动 id 或空串 |
| JSON | `narrator_voice_params` | 必须是 JSON 对象 |
| 密钥 | `llm_api_key`、`mimo_api_key` | retain/set/clear；永不回读 |

### 语义变化（对旧行为的影响）

1. `PUT /api/settings` 响应从「遮蔽后的设置视图」改为 `{applied, rejected, settings}`；
   前端 `settings.save()` 不消费返回值，因此无破坏性影响（契约升版本不需要：字段只增）。
2. 未知键不再静默写库，改为 400 `invalid_request`（契约 §8 明确要求）。
3. 凭据写失败不再静默：`rejected` 里逐键给出 `code`/`message`，且本轮普通设置已回滚。
4. 驱动变更后的停播/重配从端点搬进服务，端点不再直接摸 `session._lock`。

## 3. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/test_settings_service.py tests/test_contracts.py -q
# → 31 passed
.\\.venv\\Scripts\\python.exe scripts/gen_web_contract.py --check
# → 契约产物一致（digest 随新增模型变化）
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json
# → exit 0
```

## 4. 留给后续任务

| 项 | 归属 |
|---|---|
| `playback_plan_invalidated` 的**消费方**（重建同章音频计划、失效缓存） | P3-08 |
| 播放四标识/代次对设置变更的联动 | P3-06 |
| 设置页 UI（首次配置、密钥 retain/clear 交互、测试连接按钮） | P4-02 |
| 配置快照进任务（在跑任务用旧配置、指纹化） | P2-04 已定义预算/指纹，任务侧接线在 P3-08 |

## 5. 风险与注意

- `SettingsService.apply` 的普通设置写入是逐条 `set_setting`（各自单语句事务），
  失败时用快照回滚。SQLite 侧不是单事务，但失败路径已覆盖并测试；若要严格单事务，
  需要把 multi-key write 提到 `store.transaction()`（P1-01 已有入口），属后续优化。
- 凭据库（keyring）不可用时，`secret_store` 会退到 `secrets.json`；本文的「凭据失败」
  指两者都失败（测试用 monkeypatch 模拟）。
