# P6-03 交付报告：高级关系、事件与事实抽取的消融

> 任务：`docs/DEVELOPMENT_PLAN.md` §9 P6-03（主责：后端/验证；规模：M；依赖：P5-07、P2-07）。
> 结论：**逐项开关与消融脚本已交付，三项知识全部保留开启（维持既有默认，本次没有开启任何新项）**；真实模型的效果对照**未验证**——本机可用模型无法满足本项目的输出契约，这一项留作待办，不用它来改动主线默认。

## 1. 完成条件对照

| 完成条件 | 落地 | 证据 |
|---|---|---|
| 逐项开关做消融对比 | `extract_facts` / `extract_events` / `extract_relationships` 三个设置键；`scripts/p6/eval_extraction_ablation.py` 跑 5 组配置 | 本报告 §3 表 |
| 只保存有来源且通过发布规则的知识 | 落库仍走 `StateManager.apply_result_to_kb`（revision/plan/attempt/segment 来源齐全，`low_confidence` 不提升为确定知识）；禁用项在**解析层与发布边界各丢一次** | `tests/test_extraction_flags.py::test_disabled_extraction_is_not_written`、`::test_analyzer_masks_disabled_fields_even_if_model_returns_them` |
| 限制提示词与模型输出开销 | 关闭项只在系统提示词末尾追加禁用指令（**不重排 schema**，前缀缓存不破），节省落在输出侧；关闭项改变计划指纹，旧结果不会被误复用 | `::test_default_prompt_is_byte_identical`、`::test_plan_fingerprint_unchanged_when_all_enabled` |
| 无收益项维持关闭 | **本次没有把任何项从关闭改为开启**；三项都是改造前的既有默认 | §4 保留清单 |
| 不引入人物关系图等额外产品范围 | 只做开关与度量，没有新增实体、图谱或 UI | 改动清单 §2 |
| 不为完成 P6 改写主线验收标准 | `run_eval.py` 门禁阈值未动；`--no-*` 只是新增参数 | `git diff` 范围 |

## 2. 改动清单

| 文件 | 改动 |
|---|---|
| `src/analysis_pipeline/analyzer.py` | `ExtractionFlags`（默认全开）、`build_system_prompt`（全开时**逐字返回原提示词**，有禁用项才追加指令）、`Analyzer._mask_disabled` |
| `src/analysis_pipeline/pipeline.py` | `AnalysisPipeline(extraction=...)`；`_apply_writes` 在发布边界再丢一次禁用字段 |
| `src/analysis_pipeline/budget.py` | `plan_config(extraction=...)`：**默认全开不写入配置**（既有书籍计划指纹不变），有禁用项才新增维度 |
| `src/services/analysis_service.py` | 从设置构造 flags，传入 pipeline 与计划指纹 |
| `src/services/settings_service.py` | 白名单新增三个枚举键（`on`/`off`） |
| `scripts/run_eval.py` | 新增 `--no-facts` / `--no-events` / `--no-relationships`（消融入口，门禁阈值不变） |
| `scripts/p6/eval_extraction_ablation.py`（新增） | 确定性桩下的逐配置消融（提示词成本、知识产出、注入去向、计划身份） |
| `tests/test_extraction_flags.py`（新增 7 条） | 提示词零漂移、禁用指令、计划指纹、解析屏蔽、落库屏蔽、默认开启 |

## 3. 消融测量（确定性桩，样本 `tests/fixtures/test_novel_a.py` 3 章）

原始数据：[P6_03_EXTRACTION_ABLATION.json](P6_03_EXTRACTION_ABLATION.json)。

```powershell
.venv\Scripts\python.exe scripts\p6\eval_extraction_ablation.py --json docs/reports/refactor/P6_03_EXTRACTION_ABLATION.json
```

| 配置 | 系统提示词 | 事实行 | 事件行 | 关系行 | 注入 事实/事件/关系 | 计划变化 |
|---|---:|---:|---:|---:|---|---|
| 全开（基线） | 1091 字 | 1 | 1 | 5 | 0 / 1 / 5 | — |
| 关 facts | +46 字 | 0 | 1 | 5 | 0 / 1 / 5 | 是 |
| 关 events | +47 字 | 1 | 0 | 5 | 0 / 0 / 5 | 是 |
| 关 relationships | +61 字 | 1 | 1 | 0 | 0 / 1 / 0 | 是 |
| 全关 | +74 字 | 0 | 0 | 0 | 0 / 0 / 0 | 是 |

读法：

- **成本在输出侧，不在提示词**：关一项反而让系统提示词长 46–74 字（禁用指令）。真正省的是模型不再生成这些 section，以及不再落这些行；本次没有能测完成 token 的合规模型，故 completion 侧节省未量化。
- **产物与去向可追踪**：关掉 facts → 事实行 0 且不再注入；关掉 relationships → 关系行 0 且不再注入；关掉 events 同理。开关是端到端生效的，不是只改提示词。
- **事实注入被叙事状态去重**：`MemoryManager` 会跳过已经在 `state.important_facts` 里的内容，3 块样本里唯一一条事实因此 0 注入。长书上事实离开状态窗口后才是唯一来源，本次样本不足以证明它没用。
- **计划隔离成立**：任一禁用组合都得到新的计划指纹（`plan_changed=true`），旧结果不会被按旧指纹复用。

## 4. 效果对照：未验证（保留清单维持现状）

真实模型对照**没有做成**，原因和数字都记下来：

| 模型 | 结果 |
|---|---|
| `qwen2.5:7b-instruct`（本地） | 单章冒烟：`unknown_speaker_rate=1.0`、`chunks_done=0`、`speaker_accuracy=0`、`dialogue_coverage=0.70`、9.1 s。模型对所有对白回「未知」，结果全是 `low_confidence`，不发布知识——**无法用它区分配置差异** |
| `flint:40b-a2b-q4_1`（本地） | 单章跑超过 2 分钟预算被中止，未取得可比数据 |
| 云端模型 | 需要消耗用户额度，未在未经确认的情况下调用 |

因此保留清单按「不改主线默认」处理：

| 项 | 决定 | 依据 |
|---|---|---|
| `facts` | **保留开启**（既有默认） | 叙事状态之外唯一的长期事实通道；本次注入 0 是 3 块样本的去重结果，不足以判定无收益 |
| `events` | **保留开启** | 唯一进入提示词时间线的信息，实测 1/1 注入 |
| `relationship_updates` | **保留开启，标注风险** | 实测 5/5 注入（依赖活跃角色）；但 `_save_relationship` 无去重，模型重复描述会累积行，属长期成本 |

**没有任何一项是因为本次任务被开启的**：三项本来就是 P2 起就在跑的默认行为。要让任一项改判，用同一份脚本在满足契约的模型上复跑，按「准确率变化 vs token 成本」定，而不是按本次的结构化指标。

## 5. 遗留（下一轮的真实对照要用它们）

1. 需要一台能稳定输出 JSON 契约的模型（云端凭据或更强的本地模型），命令：
   `scripts/run_eval.py --llm-mode ollama --llm-model <model> --no-gate`（对照组加 `--no-facts` 等）。
2. 关系行无去重：真实模型下会持续累积；若真实对照显示关系有收益，去重/合并策略需单独设计。
3. 事实的长期价值需要一本多章、真实模型分析的样本才能测（本次 3 块样本落在状态窗口内）。

## 6. 验证

| 项 | 结果 |
|---|---|
| `pytest -q` | 657 passed / 1 skipped（基线 650 + 新增 7 条） |
| `python scripts/gen_web_contract.py --check` | exit 0，`version=1 digest=03d7d319d25bc801` |
| Web 端 | 本批未改前端（抽取开关是服务端设置，不进设置页） |