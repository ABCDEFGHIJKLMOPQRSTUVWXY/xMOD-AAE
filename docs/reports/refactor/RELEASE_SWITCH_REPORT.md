# P5-08 交付报告：正式用户库切换

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-08（主责：发布执行；依赖：P5-07）。
> 执行时间 2026-11-25。工具：`scripts/p5/switch_library.py`（backup / rehearse / switch / verify）。

## 1. 结论

| 步骤 | 结果 |
|---|---|
| 切换前 | schema 7：2 本书、36 章、1805 段、82 个角色、7 个分析版本，`integrity=ok`、外键 0 |
| 备份 | `dist/user-switch/backup-1`（`store.db` + `books/` + `cache/` + `manifest.json`；**不含 `secrets.json`**，约 25 MB） |
| 副本演练 | 7→11：books/chapters/segments/characters/positions 全部一致，`integrity=ok`、外键 0 |
| 就地切换 | 7→11：同样的计数全部保留，`integrity=ok`、外键 0；报告写入备份目录 `switch-report.json` |
| 切换后验收 | 用当前代码启动服务读真实库：`/api/books` 返回 2 本（`x36`、`x4`）、36 章、82 个角色、章节内容可读；`/api/contract` version=1 |

## 2. 备份与回退

- 备份目录：`D:\Github\xMOD-AAE\dist\user-switch\backup-1`（gitignored，保留 30 天）。
- 不含凭据：`secrets.json` 留在原位置，迁移不读写它；回退也不需要它。
- 回退命令（服务停止后）：

```powershell
Copy-Item dist\user-switch\backup-1\store.db "$env:APPDATA\xMOD-AAE\store.db" -Force
# 旧书文件与音频缓存已在备份里，需要时一并复制 books/、cache/
```

- 旧版本程序打开 v11 库会被 `SchemaVersionError` 拒绝（P5-04 已覆盖），回退必须恢复备份，不能靠旧程序“自动降级”。

## 3. 验收细节

- 就地迁移前后 `user_version` 7 → 11；两本书的章节/段落/角色数量逐项对比一致；
- `PRAGMA integrity_check = ok`，`PRAGMA foreign_key_check` 0 行；
- 服务读取真实库：书架 2 本、章节 36、角色 82；章节视图返回段落内容（首章非空）；
- 迁移后 `secrets.json` 未变（时间戳/大小不变），凭据仍可用。

## 4. 未做 / 建议

- 建议用户自己在页面上打开两本书、听一段、确认音色与进度符合预期（人工验收）。
- 云端 LLM 的 key 仍返回 401（用户环境），更新后可用；不影响本次切换。

## 5. 复现命令

```powershell
.venv\Scripts\python.exe scripts\p5\switch_library.py backup --out dist\user-switch\backup-1
.venv\Scripts\python.exe scripts\p5\switch_library.py rehearse --out dist\user-switch\rehearsal.json
.venv\Scripts\python.exe scripts\p5\switch_library.py switch --backup dist\user-switch\backup-1
.venv\Scripts\python.exe scripts\p5\switch_library.py verify
```
