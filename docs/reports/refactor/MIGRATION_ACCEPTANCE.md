# P5-03 交付报告：完整迁移副本演练

> 任务：`docs/DEVELOPMENT_PLAN.md` §8 P5-03（主责：后端/验证；依赖 P5-01、P1-07、P2-02、P4-06）。
> 执行时间 2026-11-25；只在临时目录构造副本，未接触真实用户库。

## 1. 结论

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 升级可重入 | 对 11 个迁移点逐一注入中断再重入 | v1 场景 11/11、v7 场景 4/4 全部补齐到 11，0 失败 |
| 人工数据无静默损失 | 迁移前后按投影列对比（书/角色/音色/设置/段落/人工覆盖/待确认/旧分析/进度） | 21 项检查全部为「不变」或「保留」 |
| 所有差异有解释 | 差异只有新增表/列与 legacy 身份登记 | 见 §3、§4；无未解释差异 |
| 旧分析可信程度如实标注 | 源文件缺失不伪造哈希；不伪造规范修订；读侧修订不自动切换 | `source_hash=NULL / verified=0`；`revision_text` 空；`reading_revision_id=NULL` |
| 不操作真实用户库 | 全部在 `tempfile.TemporaryDirectory` 内 | 脚本无真实数据路径参数 |

结论：P5-03 完成。迁移在「最老的 V1 库」和「停在 v7 的中间版本库」上都可重入、可核对，
重复对白、人工覆盖、待确认映射、旧分析与进度都没有被迁移改写。

## 2. 场景与种子

种子模块：`tests/fixtures/migration_scenarios.py`（确定性、可重放）。

| 场景 | 起始版本 | 内容 |
|---|---|---|
| v1 | 0（只有 V1 表，缺 add-column 阶段的新列） | 三本书（`b-book` 源文件故意缺失）、3 个角色、3 条音色映射、设置、三本书各自的阅读进度 |
| v7 | 7（冻结在 v7） | 一本书、两章、5 段（含两段同文本「好。」）、人工归属、人工覆盖行、待确认映射、旧分析版本/结果/attempt、进度 `3,2` |

迁移入口用应用真实路径：`CharacterStore.init_db()`（补 init_db 列 → `migrate()` 到 `CURRENT_VERSION`）。

## 3. v1 场景结果（9 项检查）

| 检查 | 结果 |
|---|---|
| 迁移到 11 | 通过 |
| 完整性检查 / 外键违规 | 通过 / 0 |
| 用户数据投影不变 | 通过（书、角色、音色、设置、进度） |
| 每本书登记 legacy 修订 | 3 本，全部 `revision_kind=legacy` |
| 源文件存在：哈希已核对 | `a-book`、`c-book` `verified=1` 且哈希与文件一致 |
| 源文件缺失：不伪造哈希 | `b-book` `source_hash=NULL`、`verified=0` |
| 阅读进度保留 | `a-book=5,3`、`b-book=0,0`、`c-book=12,4` |

说明：V1 库没有章节/段，legacy 修订的 `char_count` 为 0 —— 这是「旧库没有解析文本」的事实，不伪造。

## 4. v7 场景结果（12 项检查）

| 检查 | 结果 |
|---|---|
| 迁移到 11 | 通过 |
| 完整性检查 / 外键违规 | 通过 / 0 |
| 用户数据投影不变 | 通过（含 segments / manual_overrides / revision_mapping_pending / analysis_* ） |
| 重复对白仍是两段 | 2 行、2 个不同 id、2 个不同偏移（不按文本合并） |
| 人工覆盖行保留 | `ch0:p1:s0` 1 行 |
| 待确认映射保留 | `ch0:p1:s1` 1 行 |
| 旧分析结果保留 | 1 条 `analysis_results` + 版本 + attempt |
| 不伪造规范修订 | `revision_text` 0 行、`revision_segments` 0 行 |
| 读侧修订不被自动切换 | `reading_revision_id=NULL` |
| 阅读进度保留 | `dup-book=3,2` |
| 未映射清单可查询 | 1 段无归属对白 + 1 条待确认映射 |

## 5. 未映射清单（v7 场景）

```json
{
  "segments": [
    {"bookId": "dup-book", "chapterIndex": 0, "paraIndex": 1, "spanIndex": 1,
     "text": "「好。」", "reason": "no_speaker"}
  ],
  "pending": [{"book_id": "dup-book", "from_ref": "ch0:p1:s1", "reason": "no-match"}]
}
```

这段对白与人工指定的 `ch0:p1:s0` 文本相同、位置不同：迁移后仍能被区分，
这正是「重复对白不靠文本搜索」的回归证据。

## 6. 逐迁移点中断矩阵

对每个 `PRAGMA user_version = N` 注入 `RuntimeError`，再用真实入口重入：

| 场景 | 中断点 | 结果 |
|---|---|---|
| v1 | 1—11 共 11 个 | 全部 `interrupted=true`、重入后 11、数据投影不变、完整性通过 |
| v7 | 8—11 共 4 个 | 同上 |

合计 15 次中断，0 失败。

## 7. 未执行与边界

- 真实用户库的迁移：属 P5-08，本轮只用副本。
- 真实源文件重解析成规范修订：属 P2 的既有入口，本任务不触发；v7 场景刻意保持「不自动重解析」。
- 回退与保留策略：属 P5-04。
- 前端/浏览器：迁移只影响服务端数据，浏览器验证属 P5-05/P5-07。

## 8. 复核命令

```powershell
.venv\Scripts\python.exe scripts\p5\migrate_acceptance.py
.venv\Scripts\python.exe -m pytest tests\test_migration_acceptance.py -q
# 结果：dist/migration/migration-acceptance.json（ok=true，v1 11/11、v7 4/4、0 失败）
```
