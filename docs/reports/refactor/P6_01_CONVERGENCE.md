# P6-01 交付报告：长篇性能与重分析收敛

> 任务：`docs/DEVELOPMENT_PLAN.md` §9 P6-01（主责：后端/验证；依赖：P5-07、P2-07）。
> 结论：**收敛策略落地并有等价性证据；旧式书章节解析缓存把单章视图从 350-394 ms 降到 8.8-12.8 ms；两项都可关闭，失败退回保守策略。**

## 1. 完成条件对照

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 结果与保守全量传播等价 | 收敛判据 = 下游块真实模型输入（提示词 + 解析上下文 + 角色别名身份投影）逐字比对 | `tests/test_reanalysis_convergence.py::test_converged_run_equals_conservative_run`（两个独立库，收敛跑 vs 保守跑，对白归属/角色名/叙事状态逐项相等） |
| 失败可退回保守策略 | 判据取数异常返回 None，本轮继续按保守传播；设置 `reanalysis_convergence=off` 整体关闭 | `::test_signature_failure_falls_back_to_conservative`、`::test_setting_off_restores_conservative_propagation` |
| 不能只用摘要相似或「对白没变」判断收敛 | 判据不含任何相似度；提示词、解析上下文、身份投影三项任一变化即不收敛 | `::test_does_not_converge_when_knowledge_changes`（新角色 → 135 块全跑） |
| 以测量确认的瓶颈优化查询/缓存 | 测得旧式书单章视图 350-394 ms 全在「每次重读文件 + 重解析全书」；加 (路径, mtime, 大小) 键的解析缓存 | 本报告 §4.2 前后对照 |

## 2. 收敛判据

保守策略（P2-06）：首个命中块之后的块按时序全部重跑，直到传播上限（200 块）。
收敛策略（P6-01）：每块发布后，比较**下一块的模型输入**是否与发布前一致；
一致就说明后面所有块的输入没被这次重分析改变，余下块按旧结果复用。

判据覆盖下游块真正读到的三样东西（`AnalysisPipeline.prompt_signature`）：

1. **提示词正文** —— `build_analysis_prompt` 的输出，含前/后文、活跃角色、场景、
   叙事状态、最近对白、记忆行、人工约束。检索排序、预算裁剪的影响都在这一层体现；
2. **解析上下文** —— 最近说话人（`recent_dialogue_speakers`，按正文位置读旧归属）、
   活跃角色行、场景在场角色；这些决定后文对白能不能匹配到同一个人；
3. **身份投影** —— 全书角色/别名的语义列（名字、正式名、角色类型）。新角色/新别名
   即使没出现在下一块的提示词里，也可能会在更后面的块改变归属，因此单独覆盖。
   易变列（`last_seen`、`appearance_count`、`status`）**不进**投影，否则每块都会变、永不收敛。

为什么「下一块一致」能覆盖整条尾巴：块 k 发布时写入的知识，`first_seen_chapter`
必然 ≤ 第 k 块所在章 ≤ 第 k+1 块所在章，所以它在块 k+1 就已经可见；块 k+1 之后的
知识由未重跑的块产生，本身没变。于是可见集合在 k+1 之后处处相同，后续块的提示词
与解析上下文逐字相同。这是保守策略的**充分条件**，不是相似度近似。

收敛只在「所有直接命中块都已处理」之后才允许触发（`last_direct_sequence` 保护），
相距很远的多个目标一个都不会漏：`::test_distant_direct_targets_are_never_skipped`。

## 3. 改动清单

| 文件 | 改动 |
|---|---|
| `src/analysis_pipeline/convergence.py`（新增） | 开关读取、身份投影、摘要工具 |
| `src/analysis_pipeline/pipeline.py` | 抽出 `_prepare_inputs`（`compute_chunk` 与签名共用同一套取数）、新增 `prompt_signature`；`compute_chunk` 行为不变 |
| `src/services/analysis_service.py` | `reanalyze_range(convergence=None)`；`_assemble_context` / `_chunk_signature`；每块发布后探测；收敛时清掉本轮为上限打上的 stale 标记；摘要新增 `converged` / `converged_at` / `reused` |
| `src/storage/revisions.py`、`src/storage/repository.py` | `clear_stale_chunks` 批量清除（收敛时撤销已证明无必要的 stale 标记） |
| `src/services/settings_service.py` | 白名单新增枚举键 `reanalysis_convergence`（`on` / `off`） |
| `src/server/reader_service.py` | 旧式书章节解析缓存 `_load_legacy_chapters` + `clear_legacy_chapter_cache` |
| `web/src/app/settingsForm.ts`、`web/src/views/SettingsPage.vue` | 设置页「播放与分析」增加「重分析收敛」开关（on/off），走既有 patch 语义 |
| `scripts/p6/measure_convergence.py`（新增） | 三组对照测量（确定性桩模型，不联网） |
| `tests/test_reanalysis_convergence.py`（新增 9 条）、`tests/server/test_reader_legacy_cache.py`（新增 3 条） | 收敛等价性、反例、开关、回退、身份投影、缓存失效 |
| `tests/test_reanalysis.py` | 两条「传播语义」用例显式 `convergence=False`，作为保守传播的回归基线 |

设置键说明：`reanalysis_convergence` 走既有设置白名单与 patch 语义，默认 `on`；
关闭后行为与 P2-06 完全一致（`::test_setting_off_restores_conservative_propagation` 直接比对
`plan_reanalysis` 的范围）。

## 4. 测量

环境：Windows，Python 3.11.4；全程临时数据目录，不调真实模型、不读真实库。
原始数据：[P6_01_CONVERGENCE.json](P6_01_CONVERGENCE.json)。

```powershell
.venv\Scripts\python.exe scripts\p6\measure_convergence.py --total-chars 60000 --chunk 500 --target-chapter 3 --json docs/reports/refactor/P6_01_CONVERGENCE.json
.venv\Scripts\python.exe scripts\p2\measure_long_text.py --chars 200000 --chapter-chars 2000 --repeat 1
```

### 4.1 重分析收敛（150 块 / 命中第 3 章 / 计划范围 135 块）

| 组 | 重跑块 | 复用块 | 模型调用 | SQL | 耗时 | 收敛 |
|---|---:|---:|---:|---:|---:|---|
| 保守（`convergence=False`） | 135 | 0 | 135 | 10,922 | 0.933 s | — |
| 收敛（输入未变） | 5 | 130 | 5 | 442 | 0.078 s | 是（第 19 块） |
| 收敛（新角色，输入变了） | 135 | 0 | 135 | 19,992 | 7.024 s | 否（正确） |

省下 130 次模型调用，重分析耗时降到保守的 8.4%。收敛点在处理 5 块后到达：
前几块重跑后仍会改写自身叙事状态（活跃角色顺序等），直到下游输入逐字稳定才停——
这是判据在起作用，不是提前收工。

**未收敛时的开销**：每块多约 67 条 SELECT、约 +45 ms（7.024 s/135 对 0.933 s/135）。
真实模型单块调用是秒级，这个量级可忽略；但它不是零成本，故在报告里显式记录。

### 4.2 旧式书章节读取（20 万字 / 99 章 / 每章 64 段）

| 指标 | 改前 | 改后 |
|---|---:|---:|
| 单章视图（第 0/1/49/98 章） | 394.4 / 362.6 / 363.8 / 349.6 ms | 8.84 / 12.8 / 8.91 / 9.24 ms |
| 单章视图原文读取次数 | 1 | 0（命中缓存） |
| 顺序读 7 章 | 103.58 ms/章 | 6.35 ms/章 |
| SQL 语句/章 | 20 | 20（不变） |

规范修订路径不受影响（同一次测量 7.28-11.01 ms/章、0 次原文读取，与改前同量级）。
缓存键含 mtime 与文件大小，文件一变就重新解析：`test_file_change_invalidates_cache`。

## 5. 测试与验证

| 项 | 结果 |
|---|---|
| `pytest -q` | 642 passed, 1 skipped（基线 630 passed / 1 skipped，新增 12 条） |
| 新增用例 | 12 条（收敛 9 + 缓存 3） |
| `python scripts/gen_web_contract.py --check` | exit 0，`version=1 digest=03d7d319d25bc801`（未改契约产物） |
| `cd web && npm run test` | 23 文件 / 154 条通过（新增收敛开关 patch 用例 1 条） |
| `cd web && npm run typecheck` / `npm run build` | `vue-tsc -b` 通过；生产构建通过（2743 模块，3.27 s） |

## 6. 已知限制

- 收敛判据按「下一块的输入」判定；它证明的是可见知识未变，**不**证明模型对同一输入
  一定给同一输出。与 P2-06 的复用判据同一前提（同输入即同结果），不额外假设模型确定性。
- 收敛跑只为实际重跑的块刷新 `last_seen` / `appearance_count`，未重跑的块保留旧计数。
  这是簿记字段，不参与提示词之外的身份投影；如需严格一致，可作后续增强。
- 未收敛路径多一次上下文组装（约 +45 ms/块）。若后续测量证明它成为瓶颈，可只在
  「下一块不是直接命中块」时探测。
- 旧式书缓存按进程内 LRU(2) 保存解析结果；极少数「mtime 与大小都没变但内容变了」的
  外部改写不会被感知（正常保存路径都会改 mtime）。

## 7. P6 其余任务

P6-02（向量检索对照）与 P6-03（高级关系/事件/事实抽取消融）**未开始**，本批不改主线验收标准。