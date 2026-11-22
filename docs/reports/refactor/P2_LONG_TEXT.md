# P2 长文本、隔离与效果对照验收（P2-07）

日期：2026-11-22
范围：P2-01…P2-06 的交付物在同一套样本上复核；性能用 P0 的同一命令、同一 fixture 复测。
结论：**内容、定位、隔离三项硬门槛通过；百万字规范修订读取比 legacy 快约 30×，且不再打开原 TXT；效果指标（真实 LLM）按 P0 规则记为未执行。**

原始数据：[P2_LONG_TEXT.json](P2_LONG_TEXT.json)（百万字样本）、[P0_READER_BASELINE_NOW.json](P0_READER_BASELINE_NOW.json)（固定小说 A 复测）。

---

## 1. 环境与复跑命令

| 项 | 值 |
|---|---|
| Python | 3.11（`.venv/Scripts/python.exe`） |
| 平台 | Windows，本地临时数据目录（`XMOD_AAE_DATA_DIR`） |
| 外部调用 | 全程禁网：不调 LLM、不调 TTS |

```powershell
cd D:\Github\xMOD-AAE
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\p0\measure_reader.py --repeat 5 --json docs/reports/refactor/P0_READER_BASELINE_NOW.json
.venv\Scripts\python.exe scripts\p2\measure_long_text.py --chars 1000000 --chapter-chars 2000 --repeat 3 --json docs/reports/refactor/P2_LONG_TEXT.json
```

---

## 2. 硬门槛

### 2.1 内容完整

- 规范文本的章节区间**无缝隙铺满全文**：`"".join(章节区间) == 原文`（`tests/test_canonical.py`）。
- 段落可重建：`lead + Σ(段落 + 分隔符) + tail == 章节原文`；段落区间是原文的精确切片。
- 不足 5 字的段落与序言保留：`tests/test_canonical.py::test_short_paragraphs_and_dialogue_are_kept`、`::test_preface_is_kept_before_first_chapter`。
- 百万字样本上的同一门槛：正文重建一致；**495 个章节**（1 序言 + 494 章）；短段保留 2 处（样本内注入的「嗯。」与序言短行）。

### 2.2 定位正确

- 分段对段落**精确铺满**（无空隙、无重叠，拼接等于段落原文）：CRLF、emoji、扩展汉字、重复对白、嵌套引号五种样本逐一断言。
- 规范修订的章节视图与 legacy 黄金数据**逐字段相等**（第 0/1/99 章）：`tests/server/test_reader_canonical.py::test_canonical_view_matches_golden_without_opening_txt`。
- 重复对白按坐标而不是按文本合并：`tests/test_revision_mapping.py::test_repeated_dialogue_is_not_merged_by_text`。

### 2.3 检索隔离

- 跨书互不可见；后章角色/别名/关系/事实不可见；重新发布后旧来源自动失效；旧计划来源不可见；无来源的旧知识不注入：`tests/test_retrieval_scope.py`（7 条）。
- 被标 stale 的来源不再进入上下文：`tests/test_reanalysis_policy.py::test_stale_sources_are_excluded_from_retrieval`。

**P2 相关测试合计 126 条通过**（`test_canonical`、`test_revision_mapping`、`test_reader_canonical`、`test_retrieval_scope`、`test_reanalysis_policy`、`test_budget_plan`、`test_memory_manager`、`test_context_builder`）。

---

## 3. 百万字性能（规范修订 vs legacy）

样本：`synthetic_novel` 生成的 1,000,748 字 / 2.87 MB / 494 章；规范修订结构 31,616 段 / 93,860 个分段。

| 指标 | 规范修订（P2-03 路径） | legacy（P0 路径） | 倍数 |
|---|---:|---:|---:|
| 章节标题冷启动 | **7.8 ms**，13 条 SQL，**0 次原文读取** | 1,908.5 ms，12 条 SQL，1 次原文读取 | 244× |
| 章节标题热路径（中位） | **3.3 ms**，16 条 SQL，0 次原文读取 | 508 ms（`open_book` 重新解析） | ≈154× |
| 单章视图（第 0 / 1 / 247 / 493 章） | **22.4 / 24.0 / 32.1 / 24.0 ms**，25 条 SQL，0 次读取，峰值 8.6 MB | 1,912 / 1,883 / 1,915 / 1,864 ms，20 条 SQL，每次 1 次读取，峰值 42 MB | ≈80× |
| 连续读 7 章 | **113.1 ms（16.2 ms/章）**，合计 175 条 SQL | 3,414 ms（487.7 ms/章），7 次原文读取 | **30×** |
| 导入期一次性成本 | 解析 730 ms + 写结构 1,029 ms | 解析 510 ms + 写结构 1,093 ms | 基本持平 |

要点：

- 规范路径**一次导入后不再打开原 TXT**；章节请求只查本章结构（`revision_chapters/paragraphs/segments`）并用 `revision_text` 切片。
- 单章视图是 O(本章段落数)，与全书长度无关；legacy 是 O(全书长度)（每次重新解析全文）。
- 峰值内存 8.6 MB 来自本章视图对象与一次性查询结果；legacy 的 42 MB 来自整本解析。

---

## 4. 固定小说 A 复测（legacy 路径，P0 同命令）

| 指标 | P0 基线 | 本次复测 | 变化 |
|---|---:|---:|---:|
| `open_book` 热路径中位 | 7.94 ms | 10.95 ms | +38% |
| 单章视图（第 0 / 1 / 99 章） | 47.57 / 47.56 / 54.28 ms | 66.91 / 52.98 / 53.55 ms | +8% ~ +41% |
| 顺序读全书（100 章）/章 | 8.98 ms | 13.47 ms | +50% |
| SQL / 章 | 14.2 | 20.2 | +6 条 |

原因已定位：legacy 路径每次 `open_book` 现在要查 `books.reading_revision_id / current_revision_id` 才能决定走哪条读取路径（P2-03 的显式判定），单章再加一次同样的判定与 speaker map 的按章查询。**这是实测到的轻微回归，不是噪声**；规范路径没有这笔开销，且 legacy 路径在 P5 删除 Qt 时一并退役。

---

## 5. 新增样本与语义变更

新增样本 `tests/fixtures/corpus.py::LONG_RANGE_ALIAS`：别名「阿沅」在第 1 章出现，本名「沈沅」隔 30 段后在第 2 章揭示，用于长距离称呼/代词/身份揭示的对照（结构断言见 `test_canonical.py::test_long_range_alias_sample_keeps_positions`）。

语义变更（对用户可见，需在发布说明中写明）：

1. **短段与序言不再被丢弃**：规范修订保留全部非空段落，序言成为第 0 章（`kind=preface`），章节序号可能整体顺延。
2. **`budget_tokens` 变成总请求预算**（默认 12000 + 输出预留 1200）；旧库若存过 2000，大块分析会明确报 `BudgetError` 而不是清空上下文。
3. **两个修订指针**：`current_revision_id`（分析身份）与 `reading_revision_id`（读侧）。P2 只切读侧。
4. **升级后第一次全量分析会重跑全部块**：旧 attempt 的输入指纹是 v1（不含修订/计划/模型），与 v2 永不相等——这是「不能误复用旧结果」的代价，进度在任务里可见。
5. **重分析可能以 `partial` 结束**：传播被上限截断时，未重跑的后续块标 stale（旧结果可读、不再作为输入），任务不再报「全书完成」。

---

## 6. 未执行项（如实）

| 项 | 原因 | 后续门槛 |
|---|---|---|
| 真实 LLM 的说话人准确率 / 未知率 / 覆盖 / token 用量 | 需要凭据与外网，默认套件禁网 | 有凭据时用 `tests/metrics.py` + 固定小说 A 跑一轮；同配置才可直接对照 |
| 真实 Edge TTS / MiMo TTS 冒烟 | 需要外网与 MiMo key | Qt 退役前必须完成（REFACTOR_PLAN §13） |
| 浏览器端 DOM 坐标冒烟（emoji/CRLF 往返） | 当前只有 vitest 单测与共用 fixture；真实 DOM 用例属 P4-01 | P4-01 引入 Playwright 后执行 |
| 真实用户库（1.3 MB 级）读取复测 | 不碰真实数据 | 用户在场时用 `--allow-real-data` 单独测 |

---

## 7. 复现与判定

- 内容/定位/隔离：`pytest` 全绿即通过（P2 相关 126 条）。
- 性能：同一命令、同一 fixture 重跑 §3 §4 的 JSON，差异应能复现；JSON 已入库。
- 黄金数据**没有重录**：`tests/fixtures/golden/chapter_views.json` 在 P2 期间未修改，规范修订视图与它逐字段相等。
