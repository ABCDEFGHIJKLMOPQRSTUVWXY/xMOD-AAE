# P5-04 交付报告：切换后的回退与保留策略

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-04（主责：后端/验证；依赖 P5-03）。
> 执行时间 2026-11-25；全部在临时目录构造副本，未接触真实用户库。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 不把恢复旧快照误称无损 | `restore` 输出 `equalToSnapshot` 与 `changedTables`，文档明写「只回到快照时刻」 | 演练 A：`equalToSnapshot=true`；演练 B：先证明「裸恢复 = 丢掉新修改」再回放 |
| 不覆盖系统凭据 | 快照不复制 `secrets.json`，导出跳过 `llm_api_key`/`mimo_api_key`，恢复只写 `store.db` | 两类演练后 secrets 文件字节不变；快照目录无 `secrets.json` |
| 旧端不能误写新 schema | `SchemaVersionError` 守卫（`user_version > CURRENT_VERSION` 即拒绝） | 测试：新库 + 旧程序 → 抛错并提示「拒绝迁移与写入」 |
| 恢复步骤可由另一执行者复现 | `ROLLBACK_RUNBOOK.md` 含检查单、两类命令、判定标准、保留期限 | 手册 §2–§8 |

结论：P5-04 完成。回退工具与手册就绪；「新库无新写入」可精确回到快照，
「新库有新人工修改」必须 export → restore → replay，且报告会如实列出差异。

## 2. 工具

`scripts/p5/rollback.py`：

| 子命令 | 作用 |
|---|---|
| `snapshot` | 一致性备份 `store.db` + 人工修改导出 + 清单（schema、摘要、是否含凭据） |
| `restore` | 校验锁/版本 → 恢复 → 完整性/外键检查 → 与快照摘要对比，输出差异表 |
| `export` | 导出人工修改（进度、角色音色、音色映射、人工覆盖、非凭据设置） |
| `replay` | 把导出应用到目标库；缺表/缺行只跳过并记录 |
| `drill` | 自动跑两类情形，输出 JSON |

安全边界：快照目录没有 `secrets.json`；`replay` 遇到凭据键直接跳过并记入 `skipped`；
`restore` 在拿不到数据目录锁时拒绝（`--force` 只给确认过服务已停的人）。

## 3. 演练 A：新库没有新写入

| 项 | 结果 |
|---|---|
| 快照 schema / 摘要 | 11 / `7a3d480d…` |
| `integrityOk` | true（外键违规 0） |
| `equalToSnapshot` | true |
| `changedTables` | `[]` |
| secrets 字节 | 未变 |

## 4. 演练 B：新库已有新的人工修改

在副本上做 4 类新写入（音色映射改成 `v-new`、角色音色改成 `v-new`、进度改成 `9,9`、新增一条人工覆盖、设置写入 `v-new-n`），然后：

| 步骤 | 结果 |
|---|---|
| 裸恢复（只 restore） | 与快照一致，新修改全部消失 —— `naiveRollbackEqualsSnapshot=true` |
| export | 包含 `v-new` 音色与 2 条人工覆盖，`llm_api_key` 不在导出里 |
| restore + replay | 回放 `booksPosition=2 / characters=2 / voiceMap=2 / manualOverrides=2 / settings=2`，`skipped=[]` |
| 回放后核对 | 音色 `v-new`、进度 `9,9`、人工覆盖 2 条、叙述音色 `v-new-n` |
| secrets 字节 | 未变 |

## 5. schema 版本拒绝

- 守卫位置：`storage.migrations.migrate()`，`user_version > CURRENT_VERSION` 时抛 `SchemaVersionError`。
- 行为：旧程序打开新库直接失败，消息说明「拒绝迁移与写入」并指向本手册；不提供绕过开关。
- 回归：`tests/test_rollback.py::test_schema_newer_than_program_is_refused`。

## 6. 保留策略（摘要）

- 快照、切换后导出、旧库文件：至少保留 30 天。
- 清理条件：新库连续 14 天正常 + 人工数据抽查通过 + 用户确认不再回退。
- 清理前再做一次一致性备份；不删凭据，不删 `secrets.json`。

## 7. 未执行

- 真实用户库的切换与回退：属 P5-08；本轮全部在临时目录。
- 真实服务的启动/停止组合：由 P5-01 的启停助手与 P5-07 的复测覆盖。

## 8. 复核命令

```powershell
.venv\Scripts\python.exe scripts\p5\rollback.py drill
.venv\Scripts\python.exe -m pytest tests\test_rollback.py -q
# 结果：dist/rollback/rollback-drill.json（ok=true，两类情形都通过）
```
