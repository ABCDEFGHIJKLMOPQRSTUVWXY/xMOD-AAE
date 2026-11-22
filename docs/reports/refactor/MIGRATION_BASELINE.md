# P0-04 迁移基线与备份演练报告

> 生成：2026-11-22（Asia/Shanghai）。环境：Windows 10 / Python 3.11.4 / DSH bash，仓库 `D:\Github\xMOD-AAE\`。
> 本文只记录本轮实测到的数字与命令输出；未执行项单列在 §8，不用推断代替结果。

## 1. 结论

| 项 | 结果 | 依据 |
|---|---|---|
| 一致性备份 | 通过：在线备份到独立文件，含仅存在于 WAL 的提交 | `storage.backup.backup_database`（`Connection.backup`） |
| 复制法反证 | **失败是必然的**：源库打开时主库文件只有 4,096 B，1,062,992 B 数据在 `-wal` 里 | §4 |
| 恢复 | 通过：先写临时文件、校验后原子替换，并清掉陈旧 `-wal`/`-shm` | `restore_database` |
| 用户数据核对 | 通过：逐表行数 + 内容 md5 一致；摘要不含任何列值 | `user_data_digest` |
| 完整性/外键 | 通过：`integrity_check=ok`、`foreign_key_check` 空 | `check_database` |
| 升级中断重入 | 通过：3 个故障点全部中断后重入到 v3，用户数据不变 | §6、`MIGRATION_DRILL.json` |

## 2. 交付物

| 文件 | 作用 |
|---|---|
| `src/storage/backup.py` | 在线备份、恢复、完整性/外键检查、用户数据摘要与差异比较 |
| `tests/fixtures/migration_seed.py` | 种子库构造、旧库构造、故障注入连接、升级中断演练 |
| `tests/test_backup_restore.py` | 10 条测试：WAL 备份、复制法反证、恢复一致性、摘要检出篡改、3 个故障点的中断重入 |
| `scripts/p0/backup_db.py` | backup / restore / verify / digest 命令行；默认拒绝对真实数据目录操作 |
| `scripts/p0/migrate_drill.py` | 升级中断演练命令行，产出 `MIGRATION_DRILL.json` |
| `docs/reports/refactor/MIGRATION_DRILL.json` | 本轮演练原始结果 |
| `docs/reports/refactor/P0_READER_BASELINE_SEED.json` | 在种子库上复测的章节读取基线（P0-03 遗留项） |

## 3. 种子库规格

固定样本：`tests/fixtures/test_novel_a`（100 章 / 11,732 字 / 源文件 34,560 B），在当前 schema（`user_version=3`）上补入用户数据：

| 表 | 行数 | 说明 |
|---|---|---|
| books | 1 | `position='5,3'`（阅读进度） |
| characters / voice_map | 6 / 6 | 角色与其音色（edge-tts 固定映射） |
| chapters / segments | 100 / 948 | 结构已 sync；其中 1 段 `speaker_source='manual'` |
| scenes / scene_characters | 1 / 2 | 场景与在场角色，2 行都已回填 `character_id` |
| analysis_versions | 1 | 旧分析版本，状态 completed，并设为 `books.current_analysis_version_id` |
| analysis_results | 2 | 1 条 `ok`(0.92) + 1 条 `low_confidence`(0.31) |
| narrative_states / memory_items | 1 / 1 | 叙述状态与长期记忆 |
| relationships / character_states | 1 / 1 | 关系与角色状态 |
| processing_history | 1 | `analyze` 阶段，状态 done |
| settings | 1 | WAL 哨兵行（见 §4） |
| text_revisions / chunk_plans | 1 / 1 | P1-02 登记的 legacy 修订与冻结切块计划 |

体积：关闭连接后 286,720 B（含 P1-02 的 v4 表）；活跃 WAL 期间主库文件 4,096 B + `-wal` 1,236,032 B。

## 4. 为什么备份不能复制 store.db（实测证据）

种子库在连接保持打开时：

```text
store.db          4,096 B      ← 几乎空文件
store.db-wal  1,236,032 B      ← 99.7% 的数据在这里
```

- `backup_database` 的产物读得到 WAL 哨兵行，且没有 `-wal` 伴生文件；
- `shutil.copyfile` 的产物读不到哨兵行；在首次测量时它**连 books 表都不存在**（整份 schema 都还在 WAL 里）。主库文件里已 checkpoint 到哪一步取决于 SQLite 的自动 checkpoint 时机，所以可复现的判据只有一条：**最后一次提交永远缺**。

因此 P0-04 完成条件里的「不使用仅复制运行中 store.db 的方式作为完整备份」不是约定，而是被测试固定住的事实（`test_naive_file_copy_loses_wal_writes`）。

## 5. 备份 / 恢复 / 核对实测

| 操作 | 结果 |
|---|---|
| `backup_db.py backup`（233,472 B 种子库） | `bytes=233472`，`elapsed_ms=16.36` |
| `backup_db.py verify` | `integrity=["ok"]`、`foreign_key_violations=[]`、`user_version=3`、`journal_mode=wal` |
| `restore_database` 到新文件 | 摘要逐表一致（`diff_digests(...)["equal"] == True`） |
| `restore_database` 覆盖已存在的库 | 陈旧 `-wal` 被清除，恢复后读得到哨兵行 |
| 摘要检出篡改 | 改 `books.title` 后 `changed_tables == ["books"]` |
| 真实数据目录保护 | 对 `%APPDATA%\xMOD-AAE` 内路径执行 `verify` 被拒绝并要求 `--allow-real-data` |

摘要口径：`books/characters/voice_map/chapters/scenes/segments/scene_characters/character_aliases/character_states/relationships/narrative_states/analysis_results/analysis_versions/processing_history/memory_items` 记行数 + 内容 md5；`settings` 只记行数（可能留有历史密钥，不参与内容摘要，也不进报告）。

## 6. 升级中断演练

旧库形态：只有 V1 表（books/characters/voice_map/settings）、`user_version=0`、含 1 本书 / 1 个角色 / 1 条音色 / 1 条设置。在下列语句处注入异常模拟进程中断，然后用真实 `migrate()` 重入：

| 故障点 | 中断后版本 | 重入结果 | 用户数据 | 完整性 |
|---|---|---|---|---|
| `PRAGMA user_version = 1` | 0 | 3 | 不变 | ok |
| `PRAGMA user_version = 2` | 1 | 3 | 不变 | ok |
| `PRAGMA user_version = 3` | 2 | 3 | 不变 | ok |

用户数据对比按固定列投影（books.id/title/filepath/position、characters.id/book_id/name/voice_id、voice_map.book_id/speaker_name/voice_id、settings.key/value）——**迁移加列不算改动用户数据**，这是本轮修掉的一个误判：用 `SELECT *` 做摘要会把新增列的默认值当成数据变化。

## 7. 章节读取基线（种子库，P0-03 遗留项）

同一脚本、同一指标。左两列是同一个 fixture 种子库的两次测量，右列是 P0-04 种子库（233,472 B，含人工归属/旧分析/场景）：

| 指标 | fixture 种子（P0_BASELINE 记录） | fixture 种子（今日复跑） | P0-04 种子库（今日） |
|---|---|---|---|
| `open_book` 冷启动 | 42.23 ms | 42.94 ms | 39.10 ms |
| `open_book` 热路径中位（n=5） | 7.94 ms | 8.88 ms | 8.23 ms |
| 单章视图（第 0/1/99 章） | 47.57 / 47.56 / 54.28 ms | 53.03 / 56.03 / 70.53 ms | 52.67 / 49.32 / 50.03 ms |
| 顺序读完全书（100 章） | 897.6 ms（8.98 ms/章） | 1077.3 ms（10.77 ms/章） | 962.2 ms（9.62 ms/章） |

解读：

- **同库两次测量的差异（897.6 → 1077.3 ms，+20%）大于两种数据形态之间的差异**，说明这组基线受机器负载影响，只适合抓 2 倍级退化，不能用来判断 20% 以内的改进；重构前后对比必须同一次会话内交替测量。
- 两种形态的结构性指标完全一致：每次 `open_book` 10 条 SQL + 1 次原文读取，顺序读全书约 14 条 SQL/章。瓶颈仍是「每章重新 open_book」，与库里多出的分析行无关。
- 冷启动口径已修正：`--db` 分支不再先调用一次 `open_book`，冷启动就是进程内第一次读取（第一版实现有预热污染，冷启动一度测成 7.6 ms）。

## 8. 未执行项

| 项 | 原因 | 后续门槛 |
|---|---|---|
| 对真实用户库（`%APPDATA%\xMOD-AAE\store.db`，1.3 MB）的备份与延迟测量 | 属真实用户数据，本轮不碰；CLI 默认拒绝 | 用户在场时用 `--allow-real-data` 单独执行一次并留存回执 |
| 应用运行中、并发写入下的备份 | 演练是单线程确定性场景，未覆盖并发写 | P1-01 事务入口落地后，用多连接并发写 + 备份复测 |
| 迁移中途的 WAL 残留清理 | 演练库无活跃 WAL | P1-05 任务状态持久化后补 |

## 9. 复现命令

```powershell
cd D:\Github\xMOD-AAE
.venv\Scripts\python.exe -m pytest -q tests\test_backup_restore.py        # 10 passed
.venv\Scripts\python.exe scripts\p0\migrate_drill.py --json docs\reports\refactor\MIGRATION_DRILL.json
.venv\Scripts\python.exe scripts\p0\measure_reader.py --db <种子库路径> --book-id fixture-book --repeat 5 --json docs\reports\refactor\P0_READER_BASELINE_SEED.json
.venv\Scripts\python.exe scripts\p0\backup_db.py backup --src <src.db> --dest <backup.db>
.venv\Scripts\python.exe scripts\p0\backup_db.py restore --src <backup.db> --dest <restore.db>
```
