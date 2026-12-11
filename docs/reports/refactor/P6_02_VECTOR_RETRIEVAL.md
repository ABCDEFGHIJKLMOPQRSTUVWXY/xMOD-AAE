# P6-02 交付报告：可选向量检索对照评测

> 任务：`docs/DEVELOPMENT_PLAN.md` §9 P6-02（主责：后端/验证；依赖：P5-07、P2-07）。
> 结论：**检索层收益可复现（长距离证据召回 0/3 → 3/3，范围外泄漏 0），但端到端说话人归一未验，因此不进入正式默认配置**；混合模式保留为可选（设置 `retrieval_mode=hybrid` + 预建索引），关闭或缺索引时行为与改造前一致。

## 1. 完成条件对照

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 选独立长距离标注样本 | 别名（阿沅→沈沅）、角色重现（陈伯→陈五）、历史事件（青雀号沉船）三条证据放在第 60/65/70 块，前面铺 90 条同质旁白记忆，结构化窗口（前 50 条）必然取不到 | `tests/fixtures/vector_cases.py::CASES` |
| 对比结构化与混合检索 | 同一候选集、两种排序：`ScopedRetrieval.memory_items` vs `memory_items_hybrid` | 本报告 §4 表 |
| 召回仍受书/修订/计划/进度/来源有效性过滤 | 向量只重排 `memory_items` 已授权候选；四类诱饵（跨书/后章/旧计划/stale）实测两种模式均 0 泄漏 | `tests/test_vector_retrieval.py::test_hybrid_never_recalls_out_of_scope_decoys` |
| 索引可重建并记录模型版本 | sidecar JSON，含 `version/book_id/revision_id/chunk_plan_id/model/dim/built_at`；换模型 `matches()` 为假、旧版本文件按不可用处理 | `::test_index_roundtrip_and_rebuild_contract` |
| 准确率、错误注入、延迟、费用对照 | §4 + §5 | `scripts/p6/eval_vector_retrieval.py`、`docs/reports/refactor/P6_02_VECTOR_RETRIEVAL.json` |
| 只有可复现净收益才进默认配置 | 检索层有收益、端到端未验 → **默认保持 `structured`** | §6 结论 |
| 禁用后主流程仍完整 | 默认路径不变；`embedding` 失败/缺索引自动退回结构化 | `::test_hybrid_falls_back_when_embedder_fails`、`::test_service_defaults_to_structured_and_needs_index` |
| 不把逐书隔离变成逐书部署服务 | 单进程内共享 `ollama` embedding 服务，索引按书/修订/计划分文件，无独立服务 | `src/analysis_pipeline/vector_index.py` |

## 2. 设计：向量只重排，不扩召回

```text
当前块 → ScopedRetrieval（书/修订/计划/进度/来源有效/stale 过滤）→ 已授权候选
       → 候选正文向量 × 查询向量 → cosine 排序 → 取前 6 条 → 与结构化前 50 条合并
       → MemoryManager 生成注入行（max 12 行）
```

- **范围由 SQL 决定，向量只在其中排序**：跨书、后章、旧计划、失效来源根本进不了候选集，
  所以「相似度」无法把它们拉进来。这是 0 泄漏的结构性原因，不依赖测试兜底。
- **混合模式是结构化的超集**：结构化前 50 条原样保留，语义命中排到前面（否则会被
  `max_lines=12` 截断），剩余额度由结构化结果补齐。实测结构化行保留 6–8/12 条。
- **默认关闭**：`retrieval_mode=structured`；`hybrid` 需先建索引，缺索引/embedding 失败都
  退回纯结构化（`SemanticRecall` 抛 `EmbedderError` 时 `memory_items_hybrid` 直接返回结构化结果）。

## 3. 改动清单

| 文件 | 改动 |
|---|---|
| `src/analysis_pipeline/vector_index.py`（新增） | `OllamaEmbedder`（本地 /api/embed，批量、超时、错误归一）、`VectorIndex`（构建/保存/加载/模型匹配）、`SemanticRecall`（候选重排）、索引路径与进程内缓存 |
| `src/analysis_pipeline/retrieval.py` | `memory_items(limit=None)` 取全部候选；新增 `memory_items_hybrid`（结构化 + 语义补充，失败退回） |
| `src/analysis_pipeline/memory_manager.py` | `retrieve(..., semantic=None)`：给定时走混合检索，否则原样 |
| `src/services/analysis_service.py` | `retrieval_mode` / `embedding_model` 读取；`_semantic_recall()` 注入点（无索引/异常 → None）；两条分析循环与收敛签名统一传参 |
| `src/services/settings_service.py` | 白名单新增枚举键 `retrieval_mode`（`structured`/`hybrid`）与文本键 `embedding_model` |
| `tests/fixtures/vector_cases.py`（新增） | 标注样本、四类诱饵、`HashEmbedder`（离线确定性替身） |
| `scripts/p6/eval_vector_retrieval.py`（新增） | 对照评测脚本（`--embedder ollama|hash`） |
| `tests/test_vector_retrieval.py`（新增 8 条） | 范围隔离、窗口外证据补回、超集、失败回退、开关默认、索引契约 |

设置与 UI：`retrieval_mode` / `embedding_model` 只进服务端白名单，**不放进 Web 设置页**——
这是一项未进入默认配置的评测能力，给用户一个开关等于把未验证的延迟成本推给他。

## 4. 测量（真实 embedding：bge-m3:latest，1024 维，本地 Ollama）

环境：Windows，Python 3.11.4；全程临时数据目录，不调 LLM、只用本地 embedding。
原始数据：[P6_02_VECTOR_RETRIEVAL.json](P6_02_VECTOR_RETRIEVAL.json)。

```powershell
.venv\Scripts\python.exe scripts\p6\eval_vector_retrieval.py --embedder ollama --json docs/reports/refactor/P6_02_VECTOR_RETRIEVAL.json
```

| 样本（长距离证据，窗口外） | 结构化召回 | 混合召回 | 结构化行保留 |
|---|---|---|---|
| 别名（阿沅 → 沈沅） | ✗ | ✓ | 8/12 |
| 角色重现（陈伯 → 陈五） | ✗ | ✓ | 6/12 |
| 历史事件（青雀号沉船） | ✗ | ✓ | 8/12 |
| **合计召回** | **0/3（0%）** | **3/3（100%）** | — |

| 指标 | 结构化 | 混合 |
|---|---:|---:|
| 单次检索延迟（3 例中位数） | 1.84 ms | 70.78 ms（含 1 次 embedding 调用） |
| 索引规模 | — | 93 条 / 2.0 MB（JSON sidecar） |
| 索引构建 | — | 1.7 s（模型已热；冷启动首调约 +44 s 加载模型） |
| 外部费用 | 0 | 0（本地模型；换云端 provider 需另计） |

## 5. 错误注入（范围泄漏）

四类诱饵的正文与证据**逐字相同**，只有范围不合法；按 memory item id 判定，不按正文匹配：

| 诱饵 | 构造 | 结构化泄漏 | 混合泄漏 |
|---|---|---|---|
| 跨书 | 另一本书的同文条目 | 0 | 0 |
| 后章 | `source_chunk_sequence=110` > 查询块 104 | 0 | 0 |
| 旧计划 | 另一套 `chunk_plan` 下的同文条目 | 0 | 0 |
| stale 来源 | 来源块被 `mark_stale_chunks` 标记 | 0 | 0 |

## 6. 结论：暂不进入默认配置

**有收益**：长距离证据召回 0/3 → 3/3，且不扩大任何范围。
**还不够**：

1. **端到端未验**：本次只测检索层（证据是否进入注入清单）。主观测指标「说话人/角色归一
   准确率是否提升」需要真实 LLM 对照跑，本次未做——按 P6-02 完成条件，这属于「未证明的收益」。
2. **延迟与体积**：+69 ms/块的检索延迟（真实模型调用是秒级，占比小），但索引是 2.0 MB/93 条
   的 JSON；百万字书按十万条记忆估算不可接受，需改二进制或 sqlite blob + 增量更新。
3. **语料单一**：三条样本都是人工构造的长距离证据，覆盖面不足以支撑默认开启。

因此本轮落地为：**默认 `structured`，混合模式作为可选能力保留**，并把启用条件写进计划：
端到端对照有可复现提升 + 索引改成可增量更新的二进制/DB 存储 + 至少覆盖一类真实小说样本。

## 7. 验证

| 项 | 结果 |
|---|---|
| `pytest -q` | 650 passed / 1 skipped（基线 642 + 新增 8 条） |
| `python scripts/gen_web_contract.py --check` | exit 0，`version=1 digest=03d7d319d25bc801`（未改契约产物） |
| Web 端 | 本批未改前端（`retrieval_mode` 不进设置页，见 §3） |

## 8. 已知限制

- 索引是**全量重建**：任何新记忆条目都需要重建（评测脚本的模式）；增量更新未实现。
- 查询用整块正文做 embedding，未做分句/多向量；长块可能稀释相似度。
- `HashEmbedder` 只是离线冒烟替身（字符二元组），不能代表语义能力，报告里已区分。
- 混合模式的语义条目最多 6 条；`max_lines=12` 的窗口下实测挤掉 4–6 条结构化行，属预期取舍。

## 9. P6 其余任务

P6-01 已完成（`P6_01_CONVERGENCE.md`）；P6-03（高级关系/事件/事实抽取消融）**未开始**。