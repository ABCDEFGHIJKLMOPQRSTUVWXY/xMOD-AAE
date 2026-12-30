# P6-03 真实模型补测报告（并入 Studio P0 批次 A）

> 任务：补齐 `docs/reports/refactor/P6_03_EXTRACTION_ABLATION.md` §5 遗留 1 —— 对 P6-03 的三项抽取开关做**真实模型对照**。
> 执行日期：2026-12-30。环境：Windows 11、Python 3.11.4。
> 模型配置（来自应用设置，key 未记录）：`llm_mode=cloud`、`llm_endpoint=https://api.deepseek.com/chat/completions`、`llm_model=deepseek-flash`。
> 结论先行：**开关在真实模型下端到端生效（关 facts/events/relationships 后对应知识行数确实为 0）；但该模型说话人归属质量远低于门禁（`speaker_accuracy=0.053`、`dialogue_coverage=0.679`），4 组配置的说话人指标完全相同 → 无法据此判定三项开关的收益/成本；P6-03 的真实模型收益对照仍未完成。**

## 1. 复现

```powershell
# 密钥只从应用设置注入环境变量，不进命令行/日志（下面不显示取值）
$env:XMOD_LLM_MODE = "cloud"
$env:XMOD_LLM_ENDPOINT = "https://api.deepseek.com/chat/completions"
$env:XMOD_LLM_MODEL = "deepseek-flash"
$env:XMOD_LLM_API_KEY = & .venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'src'); from secret_store import get_secret; sys.stdout.write(get_secret('llm_api_key',''))"
.venv\Scripts\python.exe scripts\run_eval.py --no-gate
.venv\Scripts\python.exe scripts\run_eval.py --no-gate --no-facts
.venv\Scripts\python.exe scripts\run_eval.py --no-gate --no-events
.venv\Scripts\python.exe scripts\run_eval.py --no-gate --no-relationships
```

- `run_eval.py` 门禁阈值未改动；按 `P6_03_EXTRACTION_ABLATION.md` 的对照口径使用 `--no-gate` 输出指标。
- 样本：`test-novel-a`（11,930 字，100 章，28 条 ground-truth 对白，默认切块共 **59 chunks**）。
- 每次运行创建临时 SQLite；本次 4 个库快照保存在本地 `dist/studio-poc/llm_dbs/`（gitignored，约 7.5 MB，不入库）；清洗后的进度/指标日志在 `docs/reports/studio/p0_raw/`。
- 原始数据（指标 + 知识行数）：`docs/reports/refactor/P6_03_REAL_MODEL.json`（同内容副本 `docs/reports/studio/p0_raw/p6_03_summary.json`）。

## 2. 指标汇总

| 配置 | chunks_done / 59 | 角色数 | 耗时 s | JSON 修正重试 | speaker_accuracy | character_resolution_accuracy | dialogue_coverage | unknown_speaker_rate | unknown_character_rate | scene_accuracy | validation_failure_rate | matched / GT | 未达标门禁项 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 全开（基线） | 59 | 6 | 170.0 | 2 | 0.053 | 0.053 | 0.679 | 0.053 | 0.053 | 0.474 | 0.000 | 19 / 28 | 4 |
| 关 facts | 58 | 6 | 161.9 | 3 | 0.053 | 0.053 | 0.679 | 0.053 | 0.053 | 0.474 | 0.000 | 19 / 28 | 4 |
| 关 events | 58 | 6 | 200.7 | 6 | 0.053 | 0.053 | 0.679 | **0.158** | **0.158** | 0.474 | 0.000 | 19 / 28 | 6 |
| 关 relationships | 57 | 6 | 172.8 | 3 | 0.053 | 0.053 | 0.679 | 0.053 | 0.053 | 0.474 | 0.000 | 19 / 28 | 4 |

- 门禁（`run_eval.py` 未改）：speaker_accuracy ≥ 0.95、character_resolution_accuracy ≥ 0.95、dialogue_coverage ≥ 1.0、scene_accuracy ≥ 0.80；unknown_speaker_rate / unknown_character_rate / validation_failure_rate ≤ 0.10。基线 4 项未达标（`speaker_accuracy`、`character_resolution_accuracy`、`dialogue_coverage`、`scene_accuracy`）；关 events 额外触发两项 unknown 超限。
- `validation_failure_rate=0.000` 只说明已发布的段没被校验标记；`analysis_attempts` 的 verdict 显示有真实失败：基线 `ok=59`；关 facts `ok=58 / failed=1`；关 events `ok=57 / low_confidence=1 / failed=1`；关 relationships `ok=57 / failed=2`（`error_code` 均为空）。真实模型存在非确定性失败，chunks_done 才会在 57–59 之间波动。

## 3. 知识产出（落库行数，来自运行后的临时库快照）

| 配置 | relationships | memory_items 合计 | facts | events | analysis_results | scenes |
|---|---:|---:|---:|---:|---:|---:|
| 全开（基线） | 64 | 191 | 92 | 99 | 59 | 61 |
| 关 facts | 48 | 95 | **0** | 95 | 58 | 59 |
| 关 events | 46 | 98 | 98 | **0** | 58 | 58 |
| 关 relationships | **0** | 186 | 88 | 98 | 57 | 59 |

读法：
- **开关生效是确定的**：关 facts → fact 行 0；关 events → event 行 0；关 relationships → relationships 行 0。与 P6-03 确定性桩结论一致，真实模型下也成立。
- **关一项也改变了其他知识行数**：基线关系 64 行，关 facts/关 events 分别只有 48/46 行；关 relationships 时 facts 从 92 降到 88、events 98。说明实际输出受提示词/上下文/随机性共同影响，不能把消融差异直接归因成单项贡献；需要同模型多次重复或配对样本才能分离。
- **加载到上下文的知识收益未测**：本脚本只量最终库行数，没量这些 fact/event/relationship 是否进入后续 chunk 上下文并改善归属（`--no-*` 下说话人指标完全一样，说明在这套低质量归属输出上根本看不出差异）。

## 4. 质量诊断：为什么说该模型「不能用于收益判定」

基线库的角色名与 ground truth 基本一致（GT 6 人：李耀、丁铃铛、张三、李四、铁柱、玄真长老；库内出现李耀、丁铃铛、张三、李四、铁柱，`玄真长老` 变成了 `白袍老者`）。问题在归属：

- 库内预测对白段共 216 条（李耀 101、丁铃铛 97、张三 5、李四 3、铁柱 5、白袍老者 3、未知 2），而 GT 只有 28 条——测试小说中的重复/填充章节也含对白并被归属，且 `李耀`/`丁铃铛` 被过度分配。
- GT 的 28 条中 matched 19 条，其中 `speaker_accuracy=0.053` → 仅 1/19 说话人正确。样例（基线库）：`你来了。`（GT 张三）分为未知/空；`嗯，我回来了。`（GT 李四）分为李耀；`是他回来了。`（GT 张三）分为张三（正确）。
- 因此 4 组配置的指标全都是 0.053 / 0.679 / 0.474，不是「开关没作用」，而是**模型输出太差，把开关差异淹没了**。以此模型不能回答「facts/events/relationships 是否有净收益」。

## 5. 判定与对 P6-03 的影响

1. P6-03 保留清单不变（三项维持既有默认全开；本次没有开启或关闭任何默认）；P6-03 的「无收益项维持关闭」完成条件因缺少合格真实模型对照，**仍不能判为完成**，继续保持「真实模型效果对照未验证」。
2. `deepseek-flash`（按当前端点/配置）不适合作为 V2 归属与知识抽取的评测模型：speaker_accuracy 5.3%（<95% 门禁），且同一配置重跑有 1–2 个 chunk 失败（非确定性）。
3. 下一步需在**满足契约的模型**上复跑同一命令（本地更强模型，或云端换 `deepseek-chat` / 其他有额度且输出稳定的模型）；按「准确率变化 vs token 成本」判定，不改门禁阈值。P6-02 的向量检索与本次提取开关的结论都不依赖本次低质量模型结果。
4. 建议补测项（未做）：每次 LLM 调用的 token/费用采集（`run_eval.py` 目前不输出 usage）；同配置多次重复以估计随机性；更小章节切块样本之外的长上下文对照。

## 6. 产物

| 文件 | 内容 |
|---|---|
| `docs/reports/refactor/P6_03_REAL_MODEL.md` | 本报告 |
| `docs/reports/refactor/P6_03_REAL_MODEL.json` | 4 组指标、JSON 重试次数、DB 行数汇总 |
| `docs/reports/studio/p0_raw/p6_03_baseline.txt` 等 4 个 | 清洗后的 ASCII 进度/指标日志（中文进度消息因 PowerShell 重定向编码丢失，已略去） |
| `docs/reports/studio/p0_raw/p6_03_summary.json` | 与 `P6_03_REAL_MODEL.json` 相同内容的副本 |
| `dist/studio-poc/llm_dbs/p6_03_*.db` | 4 个临时评估库快照（本地，gitignored，不入库） |
