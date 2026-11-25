# 回退与保留运行手册（ROLLBACK RUNBOOK）

适用：schema 11、P5 发布候选（Vue Web + 本地 FastAPI）。执行者不必是原开发者。

## 1. 数据边界

| 对象 | 说明 |
|---|---|
| `<数据目录>/store.db` | 唯一数据库（书、章节、角色、音色、进度、分析、人工覆盖） |
| `<数据目录>/books/`、`cache/` | 原书文件与音频缓存；回退只保证库，不承诺缓存一致 |
| `<数据目录>/secrets.json` | 本机凭据回退文件；**不进快照、不被恢复覆盖、不导出** |
| `<数据目录>/.instance.lock` | 单实例锁；恢复前必须能拿到 |

回退包（快照目录）= `store.db` + `manual-export.json` + `manifest.json`。

## 2. 回退前检查单

1. 停掉服务（`scripts/p5/xmod-aae.ps1 stop` 或关闭进程），确认 `.instance.lock` 可获取。
2. 记录当前 `schemaVersion`、程序版本、数据目录绝对路径。
3. 确认快照目录里有 `manifest.json`，且 `schemaVersion` 不高于将要运行的程序支持版本。
4. 确认 `manifest.json` 的 `secretsIncluded` 为 `false`（本工具固定如此）。

## 3. 情形 A：新库没有新写入

```powershell
.venv\Scripts\python.exe scripts\p5\rollback.py snapshot --data-dir D:\xmod-data --out D:\backup\snap-20261125
# 切换失败后，服务保持停止：
.venv\Scripts\python.exe scripts\p5\rollback.py restore  --snapshot D:\backup\snap-20261125 --data-dir D:\xmod-data
```

判定：输出 `integrityOk=true`、`equalToSnapshot=true`、`changedTables=[]`。
此时可以说明「与快照一致」；仍然**不能**说「无损」——快照之后发生的事情本来就不在快照里。

## 4. 情形 B：新库已有新的人工修改

```powershell
# 1) 先把新库的人工修改导出来（不包含凭据）
.venv\Scripts\python.exe scripts\p5\rollback.py export --db D:\xmod-data\store.db --out D:\backup\new-edits.json
# 2) 恢复到切换前快照
.venv\Scripts\python.exe scripts\p5\rollback.py restore --snapshot D:\backup\snap-20261125 --data-dir D:\xmod-data
# 3) 把新人工修改回放到旧库
.venv\Scripts\python.exe scripts\p5\rollback.py replay --db D:\xmod-data\store.db --export D:\backup\new-edits.json
```

回放覆盖：阅读进度、角色音色/名称、音色映射、人工覆盖行、非凭据设置。
输出里的 `skipped` 必须逐条解释；出现 `manual_overrides` 缺失说明目标库还没有该表（v5 之前），需要人工确认。

## 5. 旧端写新库

旧程序打开 `schemaVersion` 更高的库会直接抛 `SchemaVersionError`，消息包含「拒绝迁移与写入」。
处置：升级程序，或按本文回退到旧库；不要用改 `PRAGMA user_version` 的方式绕过。

## 6. 保留期限与清理条件

| 对象 | 保留 | 清理条件 |
|---|---|---|
| 切换前快照 | 至少 30 天 | 新库连续 14 天正常、人工数据抽查通过、用户确认不再回退 |
| 切换后新库导出 | 至少 30 天 | 同上；导出文件与快照分开存放 |
| 旧库文件/旧表 | 至少 30 天 | 只在完成上述确认后删除；删除前再做一次一致性备份 |

清理记录写在切换报告（`RELEASE_SWITCH_REPORT.md`）里，不删凭据、不删 `secrets.json`。

## 7. 回退后检查单

- [ ] `restore` 输出 `integrityOk=true`、外键违规 0。
- [ ] `schemaVersion` 等于旧程序支持值，启动不再报版本错误。
- [ ] 书架数量、人工音色、阅读进度与记录一致。
- [ ] 情形 B 的 `replay` 统计与导出条目数对得上，`skipped` 有解释。
- [ ] `secrets.json` 未被覆盖，凭据仍可用（不打印、不复制）。

## 8. 演练结果

两类情形的自动演练见 `docs/reports/refactor/P5_04_ROLLBACK.md`（`scripts/p5/rollback.py drill`）。
