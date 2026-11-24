# P3-04 交付报告：角色、人工纠错与音色分配服务

> 生成：2026-11-22。基线：P3-01/02/03/05/06/07 已落地（未提交改动）。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 重分析/改名不改人工音色 | `auto_assign_missing` 只处理 `voice_id` 为空的角色；改名迁移 voice_map 而不动音色列 | `test_auto_assign_only_fills_empty`、`test_rename_preserves_voice` |
| 指定已有/新角色/清除语义一致 | `assign_speaker` 三分支共用 ManualOverrideService（事务 + 人工修订号） | `test_assign_speaker_modes` |
| 无效驱动/音色/跨书角色不部分写入 | 先整体校验（书/角色归属/驱动注册/音色非空/参数类型）再写 | `test_update_voice_validates_before_write`、`test_cross_book_character_is_rejected` |

## 2. 实现

```text
src/services/character_voice_service.py     # 新：列表/改音色/改名/自动分配/人工归属
src/character_engine/character_store.py     # + rename_character（原子：改 name + 迁移 voice_map）
src/server/deps.py                          # + get_character_voice_service()
src/server/endpoints/characters.py          # 重写：只做错误映射（400/404/409）
tests/server/test_character_voice_service.py  # 7 条
```

### 音色规则

- `update_voice`：驱动必须已注册；`voiceId` 非空且 ≤200 字符；`voiceParams` 必须是对象。
  **不校验音色是否在内置列表**——edge-tts 的可用音色远多于仓库内置的 20 个中文音色，
  白名单会误杀合法取值（已记录为显式假设）。
- 写入 `characters` 与 `voice_map` 走 `CharacterStore.update_character_voice`
  （同一连接、按书过滤），并把 `playback_plan_invalidated` 发给 P3-08 消费。
- 改名：`voice_map` 的 `speaker_name` 随显示名迁移，`voice_id/driver/voice_params`
  不变；分段归属靠 `speaker_id`（角色 id），不受改名影响；同名冲突返回 409。

### 人工归属

`assign_speaker` 分支：`character`（已有 id）/ `new`（按名取或建）/ `clear`（恢复
覆盖前的状态）。三种分支都经由 `ManualOverrideService`，因此人工修订号、事务、
"人工归属不被重分析覆盖"的保护沿用 P1-04 的既有实现。

## 3. 行为变化

1. 端点不再直接读写 store/仓库：跨书角色、非法驱动、空音色以前可能写一半，现在先校验
   后写入（零写入）。
2. 改名从"改不了"变成受支持操作（以前只能改音色）；改名前后的音色绑定由
   `rename_character` 保证。
3. 新增"自动配音只填空"的行为入口 `auto_assign_missing`（P4-03/P4-05 的按钮将直接调它）。

## 4. 验证

```powershell
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_character_voice_service.py -q   # → 7 passed
.\\.venv\\Scripts\\python.exe -m pytest tests/server/test_api_endpoints.py \
    tests/test_contracts.py tests/server/test_book_service.py -q                        # → 46 passed
```

## 5. 遗留

| 项 | 归属 |
|---|---|
| 分析完成回调里"自动配音"改为调用同一服务（当前仍走各自实现） | P3-08 接线时统一 |
| 音色试听入口 | P3-09 |
| 角色改名的 UI 入口 | P4-05 |
