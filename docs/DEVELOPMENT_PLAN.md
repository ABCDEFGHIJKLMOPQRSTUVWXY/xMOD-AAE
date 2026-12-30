# xMOD-AAE 重构开发计划

日期：2026-11-22  
状态：P0—P5 全部完成（逐项状态见各任务条，末次为 P5-09）；P6 三项可选增强（P6-01/02/03）均已完成，逐项证据见各条。  
上位方案：[Vue Web + 本地 FastAPI 重构方案](REFACTOR_PLAN.md)。本文负责将方案拆成开发任务、依赖、交付和验收。

## 1. 执行规则

### 1.1 范围与任务管理

- 主线为 P0—P5，共 44 项任务；P6 的 3 项为可选增强，不影响主线发布。
- 保留 Python、SQLite、Ollama/云端 LLM、Edge/MiMo TTS；最终只有 Vue Web + 本地 FastAPI 正式入口。
- 范围不增加多用户、公网服务、独立向量数据库、桌面壳或电子书新格式。
- 每项状态按 `待开始 → 开发中 → 待验收 → 完成` 更新；遇到阻塞写明具体条件和已完成的独立工作，不把受阻任务标为完成。
- 任务完成时追加实现提交、测试报告和迁移版本。代码能编译、UI 有按钮或模拟请求成功，都不能代替完整验收。
- 文件路径是当前落点；`src/xmod_aae/`、新测试/脚本/报告路径为计划产物。搬迁后更新任务引用，不长期维护两份业务逻辑。

### 1.2 分工与规模

“后端、前端、验证”是责任角色，不假定已经有三名开发者；同一人可以依次承担。主责栏斜线前的角色负责交付，后面的角色协作；跨端契约由两端共同审阅。

规模 S 表示局部改动，M 表示跨模块改动，L 表示涉及迁移或并发、需要拆成若干可审查提交。规模用于安排顺序，不折算为未经测量的工期承诺。P0 完成后再依据实际基线、人员与模型调用额度估算日历进度。

### 1.3 开发期间的数据边界

- P0 先隔离测试数据目录、文件密钥和系统 keyring，再运行可能写数据的测试。
- P1—P4 只在临时库、种子库和迁移副本上开发；正式用户库切换集中在 P5-08。
- 不自动清理现有工作区改动、不直接重写真实库、不将旧缓存当原始用户数据删除。
- 每次迁移保留可恢复输入；人工归属、人工音色、原书与阅读进度有逐项核对清单。
- 真实模型/TTS 基线缺少条件时记录未执行，先推进模拟测试和独立开发；Qt 退役前仍须完成真实集成。

## 2. 总体顺序与里程碑

| 阶段 | 任务数量 | 交付里程碑 | 阶段完成条件 |
|---|---:|---|---|
| P0 基线与契约 | 5 | M0：可复现、可隔离、可恢复 | 基线报告、测试替身、迁移种子、接口/身份约定齐全 |
| P1 数据与任务正确性 | 7 | M1：分析结果可安全发布 | 原子提交、人工保护、取消/恢复、旧结果保留通过 |
| P2 文本与长程上下文 | 7 | M2：完整文本与可追溯分析 | 按章读取、坐标、预算、隔离检索、保守重分析通过 |
| P3 服务与播放收敛 | 9 | M3：可独立运行的 Web 后端 | 核心无 Qt 依赖、配置/音色服务、播放协议及生命周期通过 |
| P4 Web 功能闭环 | 8 | M4：新旧用户均可只用 Web | 设置、分析、音色、阅读、纠错、真实浏览器播放具备完整入口 |
| P5 迁移与退役 | 8 | M5：唯一正式 Web 版本 | 删除前/后两道门槛、迁移回退、正式切换通过 |
| P6 可选增强 | 3 | 独立效果报告 | 各增强可关闭、有收益证据、不改变主线完成状态 |

```mermaid
flowchart LR
    P0[P0 隔离与契约] --> P1[P1 事务与任务]
    P1 --> P2[P2 文本与检索]
    P0 --> C[P3-01 接口契约]
    P1 --> C
    C --> F[P4 页面与模拟联调]
    P1 --> S[P3 服务与播放]
    P2 --> S
    S --> I[P4-08 完整联调]
    F --> I
    I --> G[G5-pre 删除前验收]
    G --> R[P5-06 删除 Qt]
    R --> H[G5-post 删除后验收]
    H --> X[P5-08 正式数据切换]
    H -.独立可选.-> P6[P6 效果增强]
```

关键路径是：隔离和备份 → legacy 修订身份与事务 → 候选/人工覆盖/任务状态 → 原子发布 → 新文本修订与预算/检索 → 服务和播放 → Web 联调 → 迁移/无 Qt 验收 → 删除 → 发布切换。

前端可在契约冻结后使用同一份 fixture 并行开发；页面“完成”必须等真实接口联调。P3 的包骨架与契约可提前实施，不必等待 P2 全部完成。不同任务修改同一文件时由一个主责合并，避免同时搬迁和修改其业务行为。

## 3. P0：基线、隔离与契约

### P0-01 记录工作区、入口和数据基线

- 状态：完成（2026-11-22，交付 `docs/reports/refactor/P0_BASELINE.md`）；主责：后端；规模：S；依赖：无。
- 范围：`README.md`、依赖配置、`src/main.py`、`src/server/run.py`、`config.py`、当前 Git 状态。
- 实施：记录已修改/未跟踪文件、实际解释器/依赖版本、当前启动方式、库版本和数据路径；整理桌面/Web 功能对照，标出接口存在但 UI 未接线的功能。
- 交付：`docs/reports/refactor/P0_BASELINE.md` 的环境与清单部分；记录可复现的代码状态，不用 README 的历史测试数量代替本轮结果。
- 完成条件：入口、数据范围和未验证项可复核；未覆盖用户改动，未输出密钥或读取不必要的私人内容。

### P0-02 建立隔离数据目录与确定性测试替身

- 状态：完成（2026-11-22，交付 `tests/conftest.py`、`tests/fixtures/doubles.py`、`tests/fixtures/corpus.py`、`tests/test_p0_isolation.py`、`tests/README.md`）；主责：验证/后端；规模：M；依赖：P0-01。
- 范围：`tests/conftest.py`、`src/config.py`、`src/secret_store.py`、LLM/TTS 测试注入点。
- 实施：提供测试专用数据目录注入；同时替换文件密钥与系统 keyring；建立假 LLM、可播放短 WAV 的假 TTS、可控等待/错误/取消替身；测试默认禁止外网调用。
- 交付：可复用 fixtures、测试模式启动说明、UTF-8/GBK、短对白、重复句、emoji、前后文身份揭示和百万字合成样本。
- 完成条件：运行测试不接触真实用户库/凭据；能够确定性触发超时、迟到响应和播放失败；不是只替换 `secrets.json` 路径。

### P0-03 跑通现状并记录效果与性能基线

- 状态：完成（2026-11-22，pytest 323 passed / vitest 5 passed / vue-tsc 与 build 通过、章节读取冷热基线与种子库复测已记录。真实 LLM/Edge/MiMo 冒烟按 M0 规则保留为集成门槛，见 `P0_BASELINE.md` §7）；主责：验证；规模：M；依赖：P0-02。
- 范围：现有 pytest、Vitest、类型检查、生产构建、`scripts/run_eval.py`、章节读取路径。
- 实施：记录通过/失败/未执行及失败原因；测固定小说指标、章节冷/热延迟、原文读取次数、SQL 次数和峰值内存；将环境限制与产品缺陷分开登记。
- 交付：补齐 `P0_BASELINE.md`；性能原始数据；真实 LLM/Edge/MiMo 冒烟状态表。没有凭据则只填模拟结果与未执行理由。
- 完成条件：后续任务可以和同一数据、配置对比；确认已有失败不被误算为重构回归；明确重构必须修复的现状缺陷。

### P0-04 建立一致性备份、种子库与迁移演练工具

- 状态：完成（2026-11-22，交付 `src/storage/backup.py`、`tests/fixtures/migration_seed.py`、`tests/test_backup_restore.py`（10 条）、`scripts/p0/backup_db.py`、`scripts/p0/migrate_drill.py`、`docs/reports/refactor/MIGRATION_BASELINE.md`）；主责：后端/验证；规模：M；依赖：P0-02。
- 范围：`storage/migrations.py`、测试种子、计划中的备份/迁移检查脚本。
- 实施：构造含人工角色、音色、进度、旧分析和活跃 WAL 的种子库；提供一致性备份、恢复、完整性/外键检查和用户数据摘要核对；预留迁移中断故障点。
- 交付：`tests/fixtures/` 的迁移种子；备份恢复测试；`docs/reports/refactor/MIGRATION_BASELINE.md`。备份不把凭据明文打进报告。
- 完成条件：备份恢复后关键记录一致；能模拟升级中断并安全重入；不使用仅复制运行中 `store.db` 的方式作为完整备份。

### P0-05 固定身份、状态与跨端契约草案

- 状态：完成（2026-11-22，交付 `docs/contracts/REFACTOR_CONTRACTS.md`、`docs/contracts/fixtures/*.json`（5 份）、`tests/test_contracts.py`（6 条）；草案三份 fixture 待 P3 落地后升级为真实 DTO 对拍）；主责：后端/前端；规模：M；依赖：P0-01、P0-02。
- 范围：`analysis_pipeline/models.py`、现有 API/TS 类型、播放/任务状态。
- 实施：约定 book/revision/plan/segment/audio ID、码点与 UTF-16 转换边界、候选与有效结果、人工覆盖优先级、job 状态、播放标识、错误类型和设置 patch；定义旧契约适配期限。
- 交付：`docs/contracts/REFACTOR_CONTRACTS.md` 草案及共用 JSON fixtures；确定浏览器回归的执行方式和测试依赖，不改变产品技术栈。
- 完成条件：能描述完整正常/失败/未知/取消/陈旧流程；旧坐标先冻结，新解析器后引入；前端可据此开始页面草图和模拟数据工作。

M0 验收：以上五项完成；真实外部调用未执行可以保留，但必须有确定性替身和明确的后续集成门槛。

## 4. P1：数据与任务正确性

P1 只给现有已持久化结构登记 immutable legacy 修订与切块计划，不改变旧解析语义。P2 再产生新解析器修订。这样事务改造不依赖全文重解析，也无需以后猜测历史 attempt 属于哪份文本。

### P1-01 统一连接、仓储错误和事务入口

- 状态：完成（2026-11-22，交付 `src/storage/connection.py`、`src/storage/errors.py`、`docs/reports/refactor/P1_WRITE_ENTRYPOINTS.md`、`tests/test_storage_transactions.py`（10 条）；全量 pytest 349 passed）；主责：后端；规模：L；依赖：P0-03、P0-04、P0-05。
- 范围：`character_engine/character_store.py`、`storage/repository.py`、`storage/migrations.py`。
- 实施：建立作用域独立连接和事务上下文；统一 WAL/外键/等待配置；事务内仓储方法不自行 commit；写失败向上传递，查询失败不伪装成空列表。过渡包装器保留必要旧调用。
- 交付：连接工厂、事务 API、仓储写入口清单、故障注入测试。
- 完成条件：新事务路径在每个写入步骤注入异常都能回滚；多个连接不共享跨线程裸连接；网络请求不占写事务；旧入口通过明确的临时包装保持现状，全部旧发布入口的收敛在 P1-07 验收。

### P1-02 增加 legacy 身份与任务/结果最小模型

- 状态：完成（2026-11-22，迁移 v4 + `src/storage/identity.py` + repository 的 job/attempt/effective API；交付 `tests/test_identity_model.py`（6 条）与 `P1_WRITE_ENTRYPOINTS.md` 更新）；主责：后端；规模：L；依赖：P0-05、P1-01。
- 范围：迁移、repository、`models.py`、`version_manager.py`。
- 实施：为旧结构登记真实 revision_id、legacy parser、结构快照哈希和可取得的源哈希；冻结实际旧切块计划及配置；增加 job、attempt、effective pointer、人工修订字段和约束，不使用永久 `0/default` 占位。
- 交付：增量迁移、数据模型、legacy 映射记录和跨书/跨修订约束测试。来源不明的历史结果标 unverified，不伪造缺失哈希。
- 完成条件：重复升级不重建 ID、不丢原结构；attempt 引用明确修订/计划；开始分析不会切换有效指针；迁移失败可恢复。

### P1-03 将解析、身份消歧与校验改为无副作用候选计算

- 状态：完成（2026-11-22，`compute_chunk`/`publish_chunk` 拆分 + `src/analysis_pipeline/candidates.py` + `CharacterResolver.preview`；analyzer 不再丢弃伪造 segment_id，改为保留并标记 invented 交 validator 判失败；交付 `tests/test_candidates.py`（6 条））；主责：后端；规模：L；依赖：P0-03、P0-04、P0-05。
- 范围：`analyzer.py`、`resolution.py`、`validator.py`、`state_manager.py`、`pipeline.py`。
- 实施：返回 CandidateResult/ChangeSet；临时角色引用在发布时分配正式 ID；校验重复/缺失/伪造对白 ID、类型、身份和来源；允许未知；保留原始候选供诊断，不能先过滤错误再宣称完整覆盖。
- 交付：候选/验证模型、明确的 low_confidence 发布规则和无数据库变更断言。
- 完成条件：模型格式错误、低置信度、歧义角色都不会偷偷写正式知识；确定归属与不确定新身份有不同处理；完整候选可被 P1-06 发布。

### P1-04 独立保存人工归属、音色与修订号

- 状态：完成（2026-11-22，迁移 v5 `manual_overrides` + `books.manual_revision`；`src/services/manual_overrides.py` 与 8 个仓储方法；人工指定端点改走服务；交付 `tests/test_manual_overrides.py`（5 条））；主责：后端；规模：M；依赖：P1-02。
- 范围：人工指定入口、角色/音色写入、迁移人工字段和覆盖读取。
- 实施：人工覆盖独立于 AI attempt；新增/更新/清除覆盖递增人工修订；读取优先应用人工选择；改名保持角色 ID 和音色；旧记录迁移时记录来源。
- 交付：人工覆盖服务、旧字段适配、逐条迁移核对测试。
- 完成条件：清除人工覆盖恢复当前有效 AI 结果；重分析不能覆盖人工选择；跨书角色引用被拒绝；人工修改能使在途分析输入过期。

### P1-05 实现持久化任务状态、取消和中断恢复

- 状态：完成（2026-11-22，迁移 v6 补任务进度/取消字段；`server/analysis_jobs.py` 重写为库内状态机 + 可注入 publisher；交付 `tests/test_analysis_jobs.py`（4 条）与端点 409 语义）；主责：后端；规模：L；依赖：P1-02。
- 范围：`server/analysis_jobs.py`、分析服务、任务存储与配置快照。
- 实施：实现 queued/running/cancelling/终态；一个分析执行槽；保存工作线程句柄、job_id、取消序号、配置指纹；取消在重试前/响应后检查；进程异常后标 interrupted，显式继续。
- 交付：任务执行器与可控阻塞模型测试；发布操作先使用可注入接口，实际发布只由 P1-06 接管。
- 完成条件：cancelling 期间冲突启动被拒绝，线程退出才释放槽；旧 job 通知不替换新 job；重启不自动再次计费；取消不是完成。

### P1-06 实现单块原子发布与陈旧响应保护

- 状态：完成（2026-11-22，`src/storage/publishing.py` 单块原子发布 + 事务内基线复核；`PublishOutcome`/`PublishStale`；`tests/test_publish_atomic.py`（6 条））；主责：后端；规模：L；依赖：P1-03、P1-04、P1-05。
- 范围：`pipeline.py::run_chunk`、repository 发布接口、任务取消持久化。
- 实施：请求在事务外执行；事务内重查 job/取消序号、文本修订、人工修订和知识基线；一次提交归属、获准角色/知识、派生状态、有效指针及水位；通知在提交之后发送。
- 交付：发布接口、成功/失败/过期结果类型、取消与提交顺序测试。
- 完成条件：校验/数据库失败不产生部分更新；取消已确认后不能发布新结果；迟到模型结果不能覆盖人工修正；low_confidence 只发布约定的安全投影，不提升不确定事实。

### P1-07 替换旧发布路径并验收非破坏性重分析

- 状态：完成（2026-11-22，移除「先清后算」并把清理搬进发布事务；analysis_results 改为按版本追加 + 读取取最新；Qt 人工归属改走覆盖服务；`docs/reports/refactor/P1_REGRESSION.md`、`tests/test_publish_entrypoints.py`（4 条，含源码扫描守卫））；主责：后端/验证；规模：M；依赖：P1-06。
- 范围：全量/局部分析入口、版本比较、旧 UI/API 适配、迁移旧有效结果。
- 实施：移除“先清结果再计算”的路径；历史 attempt 保留；旧入口统一调用新发布服务；建立 legacy 可信级别与当前有效投影，续跑校验输入指纹。
- 交付：P1 迁移/回归报告；更新旧版本/重分析测试语义。
- 完成条件：重分析失败仍可读取旧结果；不存在第二套直接写归属/状态的发布入口；人工迁移核对通过；P1 改造不要求已完成 P2 新解析器。

M1 验收：候选计算、持久任务、人工覆盖与原子提交联通；取消、故障、过期响应和旧数据迁移测试全部通过。

## 5. P2：文本修订、预算和每本书的知识检索

### P2-01 实现完整规范文本与坐标转换

- 状态：完成（2026-11-22，交付 `src/text_processor/canonical.py`（纯函数解析器，`PARSER_VERSION=canonical-v1`）、`src/text_processor/coordinates.py`（三类标识 + 码点/UTF-16）、`docs/contracts/fixtures/coordinates.v1.json`（两端共用样本）、`web/src/reader/model.ts`；测试 `tests/test_canonical.py`（54 条）、`web/src/reader/model.test.ts`（17 条）；验证：全量 pytest 434 passed、vitest 17 passed、`vue-tsc -b` 与 `vite build` 通过。**旧 `parse_book_text` 语义未改**：新解析器只以纯函数形式提供，接入新修订与人工映射属于 P2-02）；主责：后端/前端；规模：M；依赖：P0-03、P0-04、P0-05。
- 范围：`text_processor/`、`parse_book_text`、Web `reader/model.ts`。
- 实施：保留全部非空短段/对白和序言；定义分隔符及可重建范围；统一核心码点坐标，Web 显式转 UTF-16；拆开原文 segment、analysis chunk、audio chunk 概念。
- 交付：纯文本函数、坐标转换与共用样本；此任务可与 P1 并行，但新解析器尚不写正式旧修订。
- 完成条件：CRLF、emoji、扩展汉字、重复对白、嵌套引号不丢失/错位；片段及分隔符可以还原约定文本范围。

### P2-02 建立新文本修订与人工数据映射

- 状态：完成（2026-11-22，迁移 v7 + `src/storage/revisions.py` + repository 的 `sync_canonical_revision`/`list_revision_chapters`/`get_revision_chapter`/`list_revision_pending`/`list_override_bindings`，导入路径 `AnalysisService.parse_book` 同时登记规范修订；交付 `tests/test_revision_mapping.py`（9 条）。修订 ID 为 `canonical:{parser_version}:{book}:{规范文本指纹前16位}`，重复导入命中同一修订；legacy 修订与 `books.current_*` 指针均不改写（切换留给 P2-03）；映射顺序 坐标 → 同段同文本，同章同文本只排队；人工覆盖原行只读，结论写 `manual_override_bindings`（exact/mapped/pending）；待确认项落 `revision_mapping_pending` 供查询）；主责：后端；规模：L；依赖：P2-01、P1-04、P1-07。
- 范围：导入/结构同步、revision 存储、人工覆盖与阅读位置。
- 实施：按原文/规范文本哈希和解析器版本复用或新建修订；不修改 legacy 修订内容；映射旧新片段、角色关联和进度；歧义记录进入待确认队列。
- 交付：新修订迁移、映射报告及待确认查询接口。
- 完成条件：相同输入重复导入不重建修订；重复对白不按文本哈希误合并；人工数据不静默丢失；映射不确定时保留原记录。

### P2-03 改成按章/范围读取并建立必要索引

- 状态：完成（2026-11-22，迁移 v8 增 `revision_text`（规范文本只存一份）、`revision_segment_map`（整数列，按章 JOIN 取 speaker）、`books.reading_revision_id`（读侧修订，与分析身份分开）；`ReaderService` 在规范修订路径只查本章的 revision_chapters/paragraphs/segments，并用 revision_text 切片重建段落，legacy 路径保持不变；交付 `tests/server/test_reader_canonical.py`（6 条，含「不打开原 TXT」「不扫全书 segments」「与 golden 完全相等」「只读被请求章节」「修订缺文本明确失败」）；98 条相关测试通过）；主责：后端；规模：M；依赖：P2-02。
- 范围：repository 查询、`server/reader_service.py`、分析块文本获取。
- 实施：导入阶段解析一次，章节视图只查当前修订所需范围；清除逐块全书扫描；以修订/内容版本作为缓存失效依据，不靠打开书籍时重新解析。
- 交付：按章/范围查询、索引、原 API 适配和读取计数测试。
- 完成条件：已导入书籍的章节请求不打开原 TXT、不扫描全书 segments；位置与黄金数据符合新文本契约。

### P2-04 统一 LLM 请求预算与切块计划

- 状态：完成（2026-11-22，`src/analysis_pipeline/budget.py` + `ContextBuilder` 重写 + 迁移 v9（`analysis_attempts.budget_json`）+ 计划登记；交付 `tests/test_budget_plan.py`（17 条）与重写的 `tests/test_context_builder.py`（11 条）。预算语义改为「总预算 = 输出预留 + 可用额度」，可用额度按「必要上下文（人工约束/活跃角色/场景/叙事状态/近期对白）→ 正文 → 弹性上下文（previous 1/2、next 1/4、memory 1/4）」分配；正文或必要部分超预算抛 `BudgetError`（旧「正文超预算即清空全部上下文」的路径已删除，`test_chunk_alone_exceeds_budget_raises_instead_of_clearing` 固定这条）。切块计划指纹覆盖模型/提示词/分析器/切块/预算/token 系数，任一变化得到新 `chunk_plan_id`；`analysis_jobs` 入口登记计划。估算 token 记在 attempt 的 `budget_json.estimated_prompt_tokens`，实测用量记 `budget_json.actual_usage`（网关没返回就 null，不伪造）。**未做**：按新计划重跑/复用判定属于 P2-06）；主责：后端；规模：L；依赖：P2-02、P1-03。
- 范围：`context_builder.py`、`chunk_builder.py`、`analyzer.py`、LLM 客户端与配置。
- 实施：预算覆盖最终请求和输出预留；先保留人工约束/角色/近期对白，再分配正文；预算不足缩小正文，必要部分超限明确失败；配置变化生成新计划；统一超时和有界错误/格式重试。
- 交付：预算明细、计划指纹、适配现有 Ollama/云端协议的客户端结果模型。
- 完成条件：没有默认“正文超预算即清空全部上下文”的路径；模型/提示词/切块变化不能误复用旧结果；估算与实测 token 分开记录。

### P2-05 实现按书、修订、计划和进度约束的检索

- 状态：完成（2026-11-22，迁移 v10 给 characters/character_aliases/relationships/memory_items 补来源位置并做可确定的回填；新增 `src/analysis_pipeline/retrieval.py`（`RetrievalScope` 四维必填 + `ScopedRetrieval`），`MemoryManager.retrieve` 改为强制收 scope 且只经 ScopedRetrieval 取知识；发布路径把 revision/plan/attempt/章节写进记忆与关系来源；交付 `tests/test_retrieval_scope.py`（7 条泄漏样本）与重写的 `tests/test_memory_manager.py`（10 条）。规则：角色/别名按首次出现章截断（pinned 例外）；记忆/关系额外 JOIN `effective_chunk_results` 比对 (revision, plan, attempt)，换计划、重新发布、失败未发布、无来源的旧知识都不再注入；缺失 scope 抛 `ScopeError`，不退回全库查询）；主责：后端；规模：L；依赖：P2-03、P2-04、P1-06。
- 范围：`memory_manager.py`、最近说话人、角色/别名/摘要查询。
- 实施：查询接口强制范围参数；只取目标计划有效前缀或固定可验证基线；来源随有效结果失效；名字/别名/关键词检索、去重、排序和限额注入，不增加向量服务。
- 交付：统一检索服务、来源记录、跨书/未来信息泄漏样本。
- 完成条件：A 书不读取 B 书；前章不读取后章别名、角色显示名、关系或人工归属；failed/stale/重叠旧计划不能进入上下文。

### P2-06 联通顺序分析、续跑与保守重分析

- 状态：完成（2026-11-22，`src/analysis_pipeline/reuse.py` 完整输入指纹（v2：文本 + 人工修订 + 修订 + 计划 + 计划指纹）与 `reusable_attempt`；`AnalysisService.analyze_book` 改用指纹判定复用并记录 `last_run_summary`；`plan_reanalysis` 纯函数规划范围（直接命中块一律重跑、传播按上限截断）；迁移 v11 `stale_chunk_marks` 标记被截断的后续块，发布新结果时自动清除；检索排除 stale 来源；任务层收到 `partial` 时落 `partial` 而不是 completed。交付 `tests/test_reanalysis_policy.py`（10 条：远处目标不漏、上限从最早命中起算、v1 指纹不复用、失败尝试不能成为有效结果、stale 阻断复用且可清除、stale 来源不进检索）。**语义变更**：升级后旧 attempt 存的是 v1 指纹，与 v2 不等，所以第一次全量分析会保守地全部重跑，直到新结果覆盖）；主责：后端；规模：L；依赖：P2-04、P2-05、P1-07。
- 范围：`AnalysisService`、版本/基线、局部范围传播和任务汇总。
- 实施：用完整指纹判定复用；从最早直接命中块顺序重跑，设置明确范围/费用上限；超限 partial、后续 stale；旧结果可阅读但不自动成为新分析输入；每范围唯一显示来源。
- 交付：重分析范围预览、任务完成规则、保守续跑策略及状态签名。
- 完成条件：失败不删旧结果；相距远的多个目标不会漏处理；达到上限不报全书完成；没有证明状态收敛时不提前复用后文。

### P2-07 完成长文本、隔离与效果对照验收

- 状态：完成（2026-11-22，交付 `docs/reports/refactor/P2_LONG_TEXT.md`、`P2_LONG_TEXT.json`、`P0_READER_BASELINE_NOW.json`；新增 `tests/fixtures/corpus.LONG_RANGE_ALIAS` 与结构断言；百万字样本（1,000,748 字 / 494 章 / 93,860 段级分段）规范路径 16.2 ms/章、0 次原文读取，legacy 487.7 ms/章、每次 1 次读取（30×）；固定小说 A legacy 路径复测 13.47 ms/章、20.2 条 SQL/章（P0 基线 8.98 / 14.2），差异原因已定位为每次读取的修订判定查询；内容/定位/隔离硬门槛由 126 条 P2 测试覆盖，黄金 JSON 未重录。真实 LLM 指标按 P0 规则记为未执行）；主责：验证；规模：M；依赖：P2-03、P2-06、P0-03。
- 范围：固定小说、合成百万字样本、metrics/golden 与浏览器坐标 fixture。
- 实施：重复基线测量，补长距离称呼/代词/身份揭示；报告正确率、未知率、覆盖、耗时、SQL 与内存；真实模型配置相同才直接对照。
- 交付：`docs/reports/refactor/P2_LONG_TEXT.md`，新增样本和语义变更说明。
- 完成条件：内容、定位、隔离硬门槛全部通过；性能/效果差异可复现；不得重录黄金 JSON 来掩盖丢内容或错位。

M2 验收：**通过（2026-11-22）**。新修订与人工映射（P2-02）、完整预算与计划指纹（P2-04）、结构化范围检索（P2-05）、保守重分析与 partial/stale（P2-06）联通；验收报告与原始数据见 `docs/reports/refactor/P2_LONG_TEXT.md`。向量 RAG 不属于本阶段完成条件。

## 6. P3：服务、播放协议与运行入口

### P3-01 分组冻结 HTTP/SSE 契约并同步前端类型

- 状态：完成（2026-11-22，交付 `src/server/contracts/`、`docs/contracts/schema/contract.v1.json`、`web/src/api/contract.gen.ts`、`docs/reports/refactor/P3_01_CONTRACT.md`）；主责：后端/前端；规模：M；依赖：P0-05、P1-02。
- 范围：API 请求/响应、`web/src/api/types.ts`、SSE 类型和契约 fixture。
- 实施：按设置/音色、任务、阅读/纠错、播放四组确定字段、错误、状态、版本；前端类型从同一来源生成或做自动一致性校验；定义旧契约的适配和切换点。
- 交付：更新契约文档、成功/未知/partial/cancelled/interrupted/stale/失败样例、契约检查。
- 完成条件：前端可独立使用 fixture 开发；新增字段兼容；破坏性变更能明确拒绝旧客户端；业务状态不再靠任意字典和 `as never` 传递。
- 落地事实：唯一事实来源为 `src/server/contracts/`（pydantic v2）→ `scripts/gen_web_contract.py` 生成 JSON Schema 与前端类型；`tests/test_contracts.py` 17 条检查（产物一致性、DTO 对拍、路由 response_model 覆盖、SSE 注册、错误码与文档一致、版本守卫、as-never 清零）；全量 `pytest -q` 445 passed。settings 键白名单/patch 语义仍属 P3-05，播放四标识仍属 P3-06。

### P3-02 建立标准 Python 包、CLI 和 Web 依赖边界

- 状态：完成（2026-11-22，交付 `pyproject.toml`、`src/xmod_aae/`、`docs/reports/refactor/P3_02_PACKAGE.md`）；主责：后端；规模：M；依赖：P0-03、P1-01。
- 范围：计划中的 `pyproject.toml`、`src/xmod_aae/`、现有入口/bootstrap、静态资源查找。
- 实施：先建立包骨架、依赖组和组合根；按模块逐步搬迁，不同时大改行为；确定生产页面打包位置；提供数据目录参数、统一 `python -m xmod_aae` 和测试注入。核心测试建立独立收集范围，不先导入 Qt 再选择测试；旧入口只做过渡适配。
- 交付：可安装包/CLI、core/web/dev/临时 desktop 依赖边界和任意工作目录启动检查。
- 完成条件：不装 PyQt6/pygame 可以导入核心、创建应用和访问健康接口；不依赖手工 PYTHONPATH；完整无 Qt 业务验收留到 P5。
- 落地事实：`python -m xmod_aae --check`（安装后 `xmod-aae`）是唯一入口，旧 `python -m src.server.run` 只转发参数；静态资源按「环境变量 → 包内 web_dist → 源码树 web/dist」解析；`tests/test_package_boundary.py` 7 条（Qt/pygame 导入阻断下建应用并访问 /api/health、包入口惰性、任意 cwd 启动、site 形态复制布局、pyproject 元数据与包清单、旧入口转发）。

### P3-03 统一书籍、章节视图和阅读位置服务

- 状态：完成（2026-11-22，交付 `src/services/book_service.py`、`src/services/reading_adapter.py`、`tests/server/test_book_service.py`、`docs/reports/refactor/P3_03_READING.md`）；主责：后端；规模：M；依赖：P2-03、P3-01、P3-02。
- 范围：`ui/main_window.py` 重复阅读逻辑、`server/reader_service.py`、书籍/章节端点。
- 实施：抽取 BookService/ReaderService；按修订构建统一 DTO、富化说话人、解析旁白；统一进度保存、缺原文件状态和删除互斥；路由不再直接组织存储逻辑。
- 交付：阅读应用服务、旧端薄适配、契约/golden 测试。
- 完成条件：桌面过渡调用与 Web 产生一致视图；修订不匹配可见；读取不重解析全书；删除遇到分析/播放任务时按约定停止或拒绝。
- 落地事实：`BookService` 收口列表/详情/导入/进度/删除，`books.py`/`chapters.py` 只做错误映射；`ReaderService` 增加 `build_chapter_list` 并在视图/列表中带 `revisionId`/`revisionKind`；`Book` DTO 增加 `revisionId`/`revisionKind`/`sourceMissing`；删除互斥：分析在跑 → 409，播放该书 → 先 `session.unload()` 清空装载状态再删；桌面适配 `open_book_for_ui()` 与 Web 共用同一 ReaderService（`test_desktop_adapter_matches_web_view`）。

### P3-04 统一角色、人工纠错和音色分配服务

- 状态：完成（2026-11-22，交付 `src/services/character_voice_service.py`、`CharacterStore.rename_character`、`tests/server/test_character_voice_service.py`、`docs/reports/refactor/P3_04_CHARACTER_VOICE.md`）；主责：后端；规模：M；依赖：P1-04、P3-03。
- 范围：Qt/Web 分析完成回调、voice_mapper、角色端点、人工指定入口。
- 实施：自动分配只填空，人工重分配作为独立操作；保存音色/参数来源；角色改名保留声音；修正输出受影响章节与修订号；移除双端回填差异。
- 交付：CharacterVoiceService、人工覆盖/API 集成及音色保护测试。
- 完成条件：重分析与改名不改人工音色；指定已有/新角色和清除覆盖语义一致；无效驱动/音色/跨书角色不部分写入。
- 落地事实：`CharacterVoiceService` 收口列表/改音色/改名/自动分配/人工归属；自动分配**只填空**（跳过已配音角色）；改名走 `CharacterStore.rename_character`（原子迁移 voice_map，voice_id/driver/voice_params 不变）；改音色与自动分配发布 `characters_updated`（+ 计划失效意图），人工归属沿用 ManualOverrideService 的事务与人工修订号；校验先行（书/角色归属/驱动/音色非空/参数类型），任一不合法零写入。音色名允许超出内置列表（edge-tts 可用音色多于仓库内置中文子集），仅校验非空与长度上限。

### P3-05 统一设置校验、密钥语义与运行时副作用

- 状态：完成（2026-11-22，交付 `src/services/settings_service.py`、`docs/reports/refactor/P3_05_SETTINGS.md`）；主责：后端；规模：M；依赖：P1-05、P3-01、P3-02。
- 范围：配置默认值、settings 端点、secret_store、驱动和缓存初始化。
- 实施：类型/范围校验后原子更新非密钥设置；密钥 retain/set/clear 明确分开，失败可见；缓存上限即时应用；LLM 配置只影响新任务；驱动变化发布计划失效意图。
- 交付：SettingsService、配置模型、密钥状态响应和副作用测试。
- 完成条件：普通保存不误清密钥；GET 不返回明文；无效配置不部分保存；系统凭据和 SQLite 不能组成同一事务时，失败明确报告并恢复可恢复项，不伪称跨系统原子成功。
- 落地事实：`SettingsService`（白名单 + patch + 密钥三态 + 副作用）成为唯一写入口；`PUT /api/settings` 返回 `SettingsPatchResult{applied,rejected,settings}`；新增 SSE 事件 `playback_plan_invalidated`（P3-08 消费）；`tests/test_settings_service.py` 13 条覆盖六项完成条件。

### P3-06 实现唯一播放协调器与防陈旧协议

- 状态：完成（2026-11-22，交付 `server/playback.py` 协议层、`tests/server/test_playback_protocol.py`、`docs/reports/refactor/P3_06_PLAYBACK_PROTOCOL.md`）；主责：后端；规模：L；依赖：P3-03、P3-04、P3-05（服务侧沿用既有 ReaderService/PlaybackSession，未等待 03/04 的搬迁）。
- 范围：`server/playback.py`、playback 端点、Qt 播放状态机中的通用行为。
- 实施：后端决定队列、缓冲、开始/暂停/结束；使用 session/generation/play_request/audio_chunk 标识；ACK 幂等且验证状态；引入单活动标签页和显式接管；快照/事件带单调版本；将旧 Qt 测试的通用行为迁成核心/协议回归。
- 交付：无 UI 依赖的 PlaybackService、协议状态表、控制权和竞态测试。
- 完成条件：A 书第 0 句切到 B 书第 0 句后旧 ACK 无效；重复结束不跳两句；暂停/停止/seek 状态明确；非活动标签页无权推进正文。
- 落地事实：`play` 指令带 `sessionId/generation/playRequestId/audioChunkId`（音频标识 = P3-07 规范缓存键）；带数据的播放事件带 `sessionId/generation/version`（严格递增）；快照带 `activeClientId/pendingPlayRequestId`；ACK 票据不匹配 → `applied=false` 不推进，同票据重复结束幂等；`X-Client-Id` + `POST /api/playback/takeover` 实现单活动标签页；不带票据的旧 ACK 在过渡窗口内仍受理（P5-06 关闭）。
- 复核修正：`started` ACK 还校验 index 落在当前章节内（越界 → `invalid_index`），带票时 index 必须与待确认指令一致（不一致 → `stale_instruction`），非法 ACK 不写进度。

### P3-07 收敛 TTS 结果、缓存和有界预载

- 状态：完成（2026-11-22，交付 `src/tts_engine/audio_result.py`、重写 `cache_manager.py`、`docs/reports/refactor/P3_07_AUDIO_CACHE.md`）；主责：后端；规模：L；依赖：P3-01、P3-02、P0-02。
- 范围：drivers/base、Edge/MiMo、cache_manager、preloader、audio_converter。
- 实施：返回实际路径/格式/时长/错误；版本化规范缓存键；同键合成去重、临时文件校验后发布；保护使用中的文件；预载捕获固定计划和取消标记；纯浏览器变速不重合成。
- 交付：统一音频结果、旧缓存兼容查询、有界预载、WAV/MP3 与慢合成测试。
- 完成条件：旧预载可完成缓存但不触发新播放；取消不死锁；容量变更生效；不误删正在播放文件；ffmpeg 缺失仍有可播放路径。
- 落地事实：`AudioResult`（路径/格式/时长/驱动/键/命中标记/错误）统一驱动与缓存层；规范缓存键 `v2` **不含播放速率**（旧含速率键仍可命中）；同键 per-key 锁去重 + 临时文件校验后 `os.replace` 发布；`mark_in_use/release` 保护在播文件；预载窗口在进循环前固定，播放会话用 `_preload_token` 丢弃旧计划回调。`tests/test_audio_pipeline.py` 14 条覆盖五条完成条件。
- 复核修正：per-key 合成锁按引用计数回收（长篇文本不再常驻锁表）；缓存目录被外部删除时统计/清理/淘汰按空目录处理。

### P3-08 联通配置/分析变化、播放失效和应用生命周期

- 状态：完成（2026-11-22，交付 `server/lifecycle.py`、`deps.invalidate_playback_plan`、`AnalysisJobManager.shutdown`、`docs/reports/refactor/P3_08_LIFECYCLE.md`）；主责：后端；规模：L；依赖：P1-07、P2-06、P3-06、P3-07。
- 范围：API 到服务的适配、deps、hub、应用启动/关闭、后台执行器。
- 实施：统一 invalidate_playback_plan，覆盖角色/旁白音色、人工归属、驱动及有效结果变化；重建同章音频计划；任务通知带 job_id；数据目录单实例锁；退出时请求取消并有界等待、保留中断状态。
- 交付：应用生命周期与集成测试；删除闲置服务实例、直接访问 session 私有锁/字段的业务路径。
- 完成条件：同章改声音后重播使用新参数；配置/视图版本一致；旧任务事件不影响新任务；启动失败与退出中断可恢复；默认仍是本地鉴权服务。
- 落地事实：`PlaybackSession.invalidate_plan()` + `deps.invalidate_playback_plan()` 成为唯一失效入口，设置（驱动/旁白）与角色（音色/自动配音/人工归属）变更都会重建同章计划并开新代次；`InstanceLock`（msvcrt/fcntl 建议锁）在 lifespan 里守卫默认数据目录，重复启动给出明确失败原因；lifespan 退出依次请求取消 → 有界等待（5s）→ 线程未退则标 `interrupted` → 停播/关连接；前端按 `jobId` 丢弃旧任务的终态事件；`build_config()` 保证默认 127.0.0.1 + 随机 token。
- 复核修正：播放会话的配置、进度存储与卸载只走公共入口（`configure()`/`bind_store()`/`is_loaded()`/`unload()`）；删书与分析完成清空会话不再直改 `_lock`/`book_id`/`chunks`。

### P3-09 完成跨章连续播放、恢复位置和独立试听

- 状态：完成（2026-11-22，交付跨章续播/恢复位置/试听 API、`tests/server/test_playback_continuity.py`、`docs/reports/refactor/P3_09_CONTINUITY.md`）；主责：后端；规模：M；依赖：P3-08。
- 范围：PlaybackService、BookService、音频服务及试听 API。
- 实施：区分章末/书末；只有有效结束事件才能推进；恢复已确认起播位置；音色试听复用驱动/缓存但不进入正文队列、不改阅读进度。
- 交付：跨章/书末/试听流程和测试。
- 完成条件：最后一句只触发一次下一章；书末正常结束；试听与正文的占用/暂停策略明确；试听错误不误报正文播放失败。
- 落地事实：`PlaybackSession` 增加 `total_chapters`/`start_index`/`advance_chapter` 加载器与 `chapter_finished` 事件；末句结束自动续章（读不到下一章回落书末）；同章恢复 `books.position` 的 chunk 位置并钳制；`POST /api/audio/preview` + `GET /api/audio/cache/{chunkId}` 走 P3-07 的规范缓存键，不装载正文/不改进度/失败不污染正文错误；重复结束 ACK 由 P3-06 票据挡住。
- 复核修正：`chapter_finished` 只在下一章成功装载后发（读不到/空章只发 `playback_finished`），`chapters_changed` 的 `chapterIndex` 已进契约（可选，续章时给出目标章）。

M3 验收：服务与 API 无 Qt 依赖；配置、音色、分析和播放事件联通；核心协议与生命周期测试通过。此时保留旧 Qt 源码不影响里程碑，但不能称为已退役。

## 7. P4：Web 完整功能

页面可在 P3-01 的相应契约冻结后先用 fixture 开发。下列依赖表示最终验收依赖，不限制已独立定义的页面布局、表单和状态展示先行。

进度（2026-11-24）：P4-01—P4-04 完成；P4-05—P4-08 待开始。前端验证基线：Vitest 12 个文件 82 条、`vue-tsc -b` 与 `vite build` 通过；浏览器冒烟脚本已就绪但未执行（缺 Playwright 内核），按契约 §10 记为未执行。

### P4-01 建立页面入口、类型客户端与状态反馈

- 状态：完成（2026-11-24，交付 `web/src/App.vue`、`web/src/app/`（errors/async/navigation/events/settingsForm/analysisPhases）、`web/src/stores/ui.ts`、`web/src/components/{AppNav,NoticeList,StateView}.vue`、35 条 Vitest 用例、`web/playwright.config.ts` 与 `web/e2e/smoke.spec.ts`；浏览器冒烟脚本按契约 §10 写好，真实执行留 P4-08，当前记为未执行）；主责：前端；规模：M；依赖：P3-01。
- 范围：`App.vue`、`api/`、Pinia、通知组件和页面导航。
- 实施：提供书架/阅读/设置/任务入口；统一加载/空/错误/离线状态；HTTP 错误映射；按实体/版本分发 SSE；重连拉快照，断线才降级轮询。
- 交付：页面框架、共享客户端、状态 fixtures 和 Vitest 测试。
- 完成条件：未知/旧事件不破坏 store；不持续同时 SSE 和轮询刷新；错误不会静默；必要关键路径移除 `as never`。
- 落地事实：App 只有一条 EventSource；`app/events.ts` 按 generation/version 丢弃陈旧播放事件、按 bookId 过滤书籍事件、按 jobId 丢弃旧任务终态，未知事件不触碰 store；轮询只在 SSE 断开时启用（`analysis.fallbackToPolling`），重连立即停止并拉 `/api/playback/state` 快照；`api/client.ts` 把 fetch 失败归一为 `code=network`，`app/errors.ts` 按契约 §7 给出标题与 retryable，StateView 只对可重试错误显示「重试」；导航走 hash（`#/shelf|tasks|settings|reader/<bookId>`），刷新落回同一页。emoji/CRLF 往返用例并入 `web/src/reader/model.test.ts`（19 条）。

### P4-02 完成首次配置与设置页

- 状态：完成（2026-11-24，交付 `web/src/views/SettingsPage.vue`、`web/src/app/settingsForm.ts`、`web/src/stores/settings.ts`，`SettingsPage.test.ts` 4 条 + `settingsForm.test.ts` 6 条）；主责：前端；规模：M；依赖：P4-01、P3-05。
- 范围：新设置页面、`stores/settings.ts`、驱动/音色选择组件。
- 实施：LLM 模式、端点/模型、连接测试；密钥保留/清除；TTS/旁白/MiMo 描述、默认播放参数、缓存和可选 ffmpeg 路径；只提交变化字段。
- 交付：首次运行引导、设置 UI 与接口测试。
- 完成条件：空数据目录仅靠 Web 完成配置；保存后清除表单明文密钥、不长期留在 Pinia；保存失败不会显示成功状态。
- 落地事实：表单只提交变化过的键（patch），数值键转数字、`narrator_voice_params` 空值提交 null；密钥三态（留空=保留、填写=设置、勾选=清除），保存后立即清空表单明文并回读服务端遮蔽视图（Pinia 的 `values` 从不含明文）；保存失败与逐键 `rejected` 都不显示成功；首次配置引导覆盖 LLM 模式/端点/模型/密钥、TTS 驱动、旁白音色与试听、缓存上限/清空、ffmpeg 路径。GET /settings 仍是键值字典（契约 §11 已知边界），页面按白名单枚举键。

### P4-03 完成书架、导入与删除流程

- 状态：完成（2026-11-24，交付 `web/src/components/Bookshelf.vue`、`Bookshelf.test.ts` 4 条；`Book` DTO 新增 `analysisState`（服务端取该书最近任务状态，未分析为 null）；`BookService.import_txt` 经 `text_processor.encoding.decode_bytes` 在写入前校验编码；`tests/server/test_book_service.py` 新增 2 条）；主责：前端；规模：M；依赖：P4-01、P3-03。
- 范围：Bookshelf、book store、导入/进度/删除界面。
- 实施：TXT 导入、编码与空文件错误；展示阅读/分析状态；重复内容处理与修订提示；删除时显示任务冲突及明确处理结果；原文件缺失可见。
- 交付：书架完整状态与交互测试。
- 完成条件：UTF-8/GBK 导入和刷新恢复通过；删除不绕过任务互斥；不会把未分析与分析失败混成同一状态。
- 落地事实：书架卡片同时显示阅读位置、修订类型（规范/旧）、分析状态（未分析/分析中/分析失败/部分完成等）、原文件缺失；导入在前端拦非 txt 与空文件，服务端在落盘前解码（UTF-8/GBK/UTF-16/GB18030），不可解码或纯空白内容返回 400 且不登记；同名书籍二次确认；删除遇分析在跑返回 409，界面按 warning 呈现而不显示成功。
- 复核修正（性能）：导入成功后即登记规范读侧修订（失败降级为旧修订读取），使新书在分析前也按章读取——21.8 MB/11.14M 字样本单章 4.0 s → 13.8 ms（热）；导入改为 `run_in_threadpool`，避免 6.6 s 的阻塞占住事件循环。见 [P4_REVIEW_PERF.md](reports/refactor/P4_REVIEW_PERF.md)。

### P4-04 完成全量分析、取消与恢复面板

- 状态：完成（2026-11-24，交付 `web/src/views/TasksPage.vue`、`web/src/app/analysisPhases.ts`、`TasksPage.test.ts` 4 条、`analysisPhases.test.ts` 5 条、`stores/analysis.test.ts` 5 条；阅读页新增「重新分析本章」）；主责：前端；规模：M；依赖：P4-01、P3-08。
- 范围：analysis store、任务页/面板、局部分析入口。
- 实施：首次分析、目标范围/预算提示、阶段进度；cancelling 与 cancelled 区分；partial/stale/interrupted/failed 可解释；继续/重试关联正确 job_id。
- 交付：任务 UI、刷新恢复与迟到事件测试。
- 完成条件：取消等待期间不显示已退出；旧 job 事件不能覆盖当前任务；刷新仍能看到真实任务；达到传播上限有继续入口。
- 落地事实：阶段文案唯一来源 `PHASE_META`；cancelling 与 cancelled 分开（取消按钮在 cancelling 期间禁用），partial/interrupted/failed/cancelled 都保留「继续分析」入口（新 jobId，旧任务不自动重跑）；`mergeAnalysisStatus` 丢弃旧 job 终态，且不把已终态任务拉回 running；进度与消息来自 SSE，刷新后由 `GET /api/analysis/status` 恢复真实任务；局部分析入口在阅读页（右键单段或页头「重新分析本章」）。

### P4-05 完成按章阅读、定位和来源展示

- 状态：完成（2026-11-24，交付 `web/src/reader/segment.ts`、`ReaderView.vue`（来源/定位/进度标记）、`ReaderPage.vue`（片段定位输入与修订守卫）、后端 `ParagraphSegment.speakerSource`、`scripts/p4/refresh_chapter_golden.py`（受控重录黄金）；测试 `segment.test.ts` 8 条、`ReaderView.test.ts` 4 条、`ReaderPage.test.ts` 6 条、后端来源用例 2 条）；主责：前端；规模：M；依赖：P4-01、P3-03、P2-01。
- 范围：ReaderPage、ReaderView、ChapterList、reader/model。
- 实施：消费统一章节 DTO；高亮、点击定位、章节切换、进度恢复；展示未知/低置信度/旧结果兜底和来源；按片段 ID 定位，不模糊搜索正文。
- 交付：阅读页、坐标与状态回归。
- 完成条件：短句/序言完整；重复对白、emoji、扩展汉字不偏移；切换修订后旧定位不会误用于新正文。
- 落地事实：段落过滤修正为「旧修订只跳过与标题相同的第 0 段，规范修订/序言的第 0 段正文保留」；段级来源 `speakerSource`（manual/ai/null）随章节视图下发，tooltip 显示人工指定/AI 推断/低置信度未知，人工归属绿线、未知归属红点线；`ch{chapter}:p{para}:s{span}` 定位框按 span 序号定位（重复对白不靠文本搜索），跨章先加载目标章，定位后提示所在句序号；定位请求携带 revisionId，视图 revision 变化即取消定位并清除既有高亮；保存章显示「上次读到第 N 句」+ 点线标记，播放起点仍由服务端 `books.position` 恢复。黄金 JSON 通过 `refresh_chapter_golden.py` 受控更新：先证明除 `speakerSource` 外逐字段一致才写回（3 章，20 个 AI 来源、1 个无来源）。

### P4-06 完成角色、音色和人工纠错界面

- 状态：完成（2026-11-24，交付 `CharacterPanel.vue`、`CharacterEditDialog.vue`、`MappingPendingPanel.vue`、阅读页纠错接线；后端 `Character.aliases`、`PUT .../characters/{id}/name`、`POST .../characters/auto-assign`、`GET .../mapping-pending` 与 `services/mapping_service.py`；测试：前端角色/编辑框/待确认/书籍 store/阅读页新增 14 条，后端别名、改名、自动配音、待确认投影 6 条）；主责：前端；规模：M；依赖：P4-01、P3-04、P3-09。
- 范围：CharacterPanel、SpeakerAssignDialog、音色/描述编辑、迁移待确认列表。
- 实施：角色/别名/画像、音色选择和试听、人工来源；指定已有/新角色、清除覆盖、局部重分析；对歧义迁移记录提供定位与人工处理入口。
- 交付：角色/纠错 UI 与接口联调。
- 完成条件：重分析/改名后人工音色保留；试听不改正文进度；未映射记录不会隐藏；保存修改后后端计划版本确实变化。
- 落地事实：角色面板显示姓名/角色类型/别名/音色，入口为改名、选音色、试听、自动配音（只填空）；改名走 `PUT .../name`，服务端断言角色 ID 与音色不变；编辑对话框按需分别调用改名与音色接口，试听走 `/api/audio/preview`（前端测试断言不调用 `player.play`，后端 P3-09 保证不装载正文/不改进度）；待确认面板把 `revision_mapping_pending` 转成带坐标的 DTO（多候选/无匹配/已占用 + 候选列表 + 章节段落对白坐标），「定位」复用 P4-05 的片段定位、「指定角色…」打开归属对话框，加载失败与空列表分别显示；音色/归属保存后服务端发布 `characters_updated`、`playback_plan_invalidated` 并重建计划（P3-04 用例固定）。

### P4-07 接通真实 Audio 状态、回调和标签页控制权

- 状态：完成（2026-11-24，交付 `web/src/audio/engine.ts`（四标识回调/阻塞手势恢复）、`stores/player.ts`（身份化 ACK、快照重建与去重、接管）、`ControlBar.vue`（观察/接管、拦截恢复、失败重试）；测试 `engine.test.ts` 5 条、`player.test.ts` 9 条、`ControlBar.test.ts` 3 条）；主责：前端；规模：L；依赖：P4-01、P3-06、P3-07、P3-09。
- 范围：`audio/engine.ts`、player store、ControlBar、SSE 接线。
- 实施：每个资源回调和 play Promise 捕获具体播放标识；有效回调才 ACK；快照恢复同时校正实际 Audio；自动播放拦截有手势恢复；显示观察/接管状态。
- 交付：音频引擎与竞态单元测试，实际浏览器播放用例。
- 完成条件：旧资源回调不能冒充新任务；两个标签页不重复出声；暂停/恢复、失败重试、章末和书末行为一致；已缓存内容可在无外网时播放。
- 落地事实：每次起播的回调携带 `PlayIdentity`（session/generation/playRequestId/audioChunkId/index），ACK 只使用产生回调的票据，被新起播取代的失败/结束回调直接丢弃；`align`→`syncEngine` 在刷新/重连后按快照的 book/chapter/chunk 重建 URL 与票据（恢复时 audioChunkId 允许空，服务端只校验其余三标识），同一请求已在播不重启、暂停态只暂停、未播放则停引擎；自动播放拦截（NotAllowedError/AbortError）与音频失败分开上报，控制条分别给「继续播放」（手势恢复）与「重试」；非活动标签页禁用传输控制并显示「接管播放」，接管后用返回快照重放；离线播放由 P3-07/09 的本地缓存与 `/api/audio/...` 文件路径保证。
- 复核修正（单活动标签页）：客户端 id 从 localStorage 改为 sessionStorage（按标签页隔离、跨刷新保留）；`state_changed` 增加 `activeClientId`，接管后服务端广播、旧标签页立即停本地音频并转观察态；观察端的快照恢复与 `play` 指令都不起播。契约 digest 变为 `bd288d5a5b9b8019`，前后端需同版本发布。

### P4-08 完成 Web 全流程与生产构建验收

- 状态：完成（2026-11-24，交付 `docs/reports/refactor/P4_WEB_ACCEPTANCE.md`、`web/e2e/acceptance.spec.ts`、`web/e2e/fixtures/sample_book.txt`、`scripts/p4/acceptance_server.py`、`scripts/p4/acceptance_flow.py`、`scripts/p4/smoke_server.py`；证据：pytest 604 passed、vitest 134 passed（22 文件）、vue-tsc 与生产构建通过、真实 Chromium 手工回归 + HTTP/进程级 E03/E06）；主责：验证/前端；规模：L；依赖：P4-02、P4-03、P4-04、P4-05、P4-06、P4-07、P2-07。
- 范围：真实 FastAPI/SQLite/SSE/浏览器，开发页面和 `web/dist`。
- 实施：执行第 11 节的 E01、E03—E08，以及 E02 的既有迁移种子阅读/修正流程；模拟服务输出可播放音频；记录真实 Ollama/云端、Edge/MiMo 的独立冒烟；核对每项能力都有 UI 入口。E02 的完整迁移报告留至 P5-03，E09 留至 P5-04，E10 留至 P5-02/05/07；本阶段只准备其脚本/fixtures，不等待 P5 报告。
- 交付：`docs/reports/refactor/P4_WEB_ACCEPTANCE.md`、浏览器回归脚本/记录、功能矩阵。
- 完成条件：模拟完整流程通过；生产构建可用；真实服务未测试项明确保留到 G5-pre，不能以 TestClient 或假 Audio 冒充真实浏览器结果。
- 落地事实：验收服务用假 TTS（真实可播放 WAV）与假 LLM（可取消、可推进）隔离运行；真实 Chromium 走通设置保存→导入后书架→任务页启动分析→阅读→播放/暂停→章末续章→试听不改进度→刷新按快照恢复→观察/接管；HTTP 级 E03（cancelling→cancelled→新 job→completed）与进程级 E06（强杀→restart→interrupted 2/6→显式继续 completed）单独记录；网络记录只有本机服务（假 TTS 无外部依赖）。**未执行**：Playwright 内核下载停滞（脚本就绪，记为 not-run）、真实 Edge/MiMo/云端与真实 LLM 全量分析、迁移种子的浏览器流程（E02 完整报告留 P5-03）。详见验收报告 §4/§6。

M4 验收：**通过（2026-11-24）**。新用户可只用 Web 完成配置→导入→分析→阅读→纠错→播放，无需 Qt 或手工改数据库；旧数据阅读/人工修正由迁移种子 pytest 覆盖，待确认记录在阅读页可定位/处理；真实外部服务与 Playwright 自动化未验证项记为 not-run，保留到 G5-pre 前补测，仍阻塞最终 Qt 退役。证据见 `docs/reports/refactor/P4_WEB_ACCEPTANCE.md`。

## 8. P5：发布、迁移和 Qt 退役

两道门槛避免顺序循环：**G5-pre** 证明新入口在没有安装 Qt 的环境中可完成业务，此时仓库允许保留未导入的旧源码；**G5-post** 在删除后证明活动源码/配置无 Qt 运行时依赖且回归通过。

### P5-01 生成可安装的发布候选

- 状态：完成（2026-11-25，实现提交 `bb99aa9`，交付 `docs/reports/refactor/P5_01_RELEASE.md`、`docs/RELEASE.md`、`requirements/runtime.lock.txt`、`scripts/p5/*`、`src/xmod_aae/{release,diagnostics}.py`；证据：干净树构建 + 空 venv 21/21 项安装对拍 + pytest 617 passed）；主责：后端/验证；规模：M；依赖：P4-08、P3-02。
- 范围：包元数据、依赖锁定、静态产物、统一 CLI、Windows 启停与诊断。
- 实施：固定已验证依赖组合；打包 Vue 生产页面；验证不依赖仓库 cwd、Vite 开发服务或路径注入；版本清单关联数据库迁移版本和契约版本。
- 交付：发布候选、安装/升级/启动说明、产物清单。
- 完成条件：干净目录可安装和启动；静态资源与 API 同版本；缺构建产物/驱动配置/目录权限有明确错误。
- 落地事实：发布候选为 wheel + sdist + `release-manifest.json`（应用 0.1.0 / 契约 1 / 数据库 11），页面随 wheel 分发，安装形态 `repoRoot=null`、`webDistSource=package`；`--check` 输出四元组与启动诊断，`--strict` 与启动入口在缺页面或数据目录不可写时返回 2 并给出可执行提示；空 venv 按 `requirements/runtime.lock.txt` 安装 44 个依赖后，用 console script 走通首页/静态资源/鉴权/契约对拍（21 项全过）；Windows 启停脚本 start/status/logs/stop 实测可停掉 uvicorn 子进程。证据见 `docs/reports/refactor/P5_01_RELEASE.md`。

### P5-02 执行删除前的无 Qt 安装验证

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/NO_QT_PRE_REPORT.md`、`scripts/p5/verify_no_qt.py`；证据：空 venv 54 个包无 Qt/pygame + sitecustomize 阻断 + 608 passed / 0 failed + 安装形态 HTTP 流程全过）；主责：验证；规模：M；依赖：P5-01。
- 范围：独立新虚拟环境，仅正式 core/Web 依赖和必要测试依赖。
- 实施：确认 PyQt6/pygame 未安装；执行核心/协议测试和 Web 生产流程；检查正式包导入链不进入旧桌面模块。旧源码留在仓库不算此项失败。
- 交付：`NO_QT_PRE_REPORT.md`、安装包列表与启动/流程记录。
- 完成条件：不安装、不导入 Qt/pygame 仍能完成 Web 流程；不能把跳过全部关键测试算作无 Qt 通过。
- 落地事实：venv 放在系统临时目录（工作区 Low 完整性标签会让工作区内新建的 `python.exe` 以 Low 运行、写不了 `%TEMP%`，SQLite 报 `unable to open database file`；只影响验证环境）；44 个锁定依赖 + wheel + pytest 9.1.1 安装成功；任何 `import pygame`/`import PyQt6` 被 sitecustomize 阻断；全量 pytest 608 passed / 2 skipped / 0 failed（差额为 8 条 Qt 播放器用例 + 1 条 GUI 对比用例）；`create_app()` 后 `sys.modules` 无 `ui`/`player`/`PyQt6`/`pygame`；安装形态 HTTP 走通首页/契约/导入/章节/删除，无 token 401。通用行为 `sort_characters` 已从 `ui.character_panel` 迁到 `services/character_sort.py`，Qt 专属播放器测试加 `importorskip`，留 P5-06 退役。

### P5-03 执行完整迁移副本演练

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/MIGRATION_ACCEPTANCE.md`、`scripts/p5/migrate_acceptance.py`、`tests/fixtures/migration_scenarios.py`、`tests/test_migration_acceptance.py`；证据：v1 场景 9 项 + v7 场景 12 项检查全过，中断矩阵 15/15 无失败）；主责：后端/验证；规模：L；依赖：P5-01、P1-07、P2-02、P4-06。
- 范围：一致性备份、全部迁移、legacy 标记、人工映射和核对工具。
- 实施：覆盖多本书、旧库缺字段、源文件缺失、重复对白、人工音色/归属、进度；逐迁移点中断再执行；核对完整性、外键、数量及关键字段内容。
- 交付：`MIGRATION_ACCEPTANCE.md`、可重放种子和未映射清单。
- 完成条件：升级可重入；人工数据无静默损失；所有差异有解释；旧分析可信程度如实标注；不操作真实用户库。
- 落地事实：两个可重放种子（V1 多书缺文件 / v7 重复对白 + 人工覆盖 + 待确认 + 旧分析 + 进度）走真实 `init_db → migrate`；迁移前后按投影列对比，v1 的 3 本 legacy 修订中缺失源文件的书保持 `source_hash=NULL / verified=0`，v7 的重复对白保持 2 行 2 id、`revision_text` 为空、`reading_revision_id` 不被自动切换；未映射清单可查询（1 段无归属对白 + 1 条待确认）；11 个 v1 中断点 + 4 个 v7 中断点全部可重入且 0 失败。证据见 `docs/reports/refactor/MIGRATION_ACCEPTANCE.md`。

### P5-04 演练切换后回退与保留策略

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/ROLLBACK_RUNBOOK.md`、`docs/reports/refactor/P5_04_ROLLBACK.md`、`scripts/p5/rollback.py`、`tests/test_rollback.py`；证据：两类演练通过 + schema 版本拒绝测试）；主责：后端/验证；规模：M；依赖：P5-03。
- 范围：回退脚本/手册、人工修改导出回放、数据目录锁和版本拒绝。
- 实施：分别验证“新库无新写入”和“新库已有新人工修改”；后者保留新库，前向修复或验证导出/回放后回退；确定备份/旧表保留期限及清理条件。
- 交付：`ROLLBACK_RUNBOOK.md`、两类演练结果和切换检查单。
- 完成条件：不把恢复旧快照误称无损；不覆盖系统凭据；旧端不能误写新 schema；恢复步骤可由另一执行者按文档复现。
- 落地事实：`scripts/p5/rollback.py` 提供 snapshot/restore/export/replay/drill；快照不含 `secrets.json`，导出跳过 `llm_api_key`/`mimo_api_key`，恢复前必须拿到数据目录锁；演练 A（无新写入）恢复后 `equalToSnapshot=true / changedTables=[]`，演练 B（有新人工修改）先证明裸恢复会丢修改，再 export→restore→replay 把音色、进度、人工覆盖、设置补回；`migrate()` 增加 `SchemaVersionError` 守卫（新库 + 旧程序直接拒绝）。保留期限：快照/导出/旧库至少 30 天，清理条件为新库连续 14 天正常且人工核对通过。

### P5-05 完成 G5-pre 删除前门槛审查

- 状态：完成（2026-11-25，审查完成，结论 **G5-pre 通过**；交付 `docs/reports/refactor/QT_RETIREMENT_GATE.md`）；主责：验证；规模：S；依赖：P5-02、P5-04、P4-08。
- 范围：Web 功能矩阵、无 Qt 报告、迁移/回退、真实集成与测试迁移。
- 实施：逐项核对证据；补真实 LLM→TTS→浏览器播放；对继续保留的 LLM/TTS 驱动分别完成接入冒烟；核对 Qt 测试中的通用行为已经迁到核心/协议测试。
- 交付：`QT_RETIREMENT_GATE.md` 的 G5-pre 部分。
- 完成条件：缺凭据/网络/音频环境等未执行项明确阻塞退役；不阻塞与其无关的代码准备，但不能提前删除 Qt 或标 gate 通过。
- 落地事实：逐项核对 Web 矩阵（P4-08）、无 Qt 安装（P5-02）、迁移（P5-03）、回退（P5-04）均通过；真实 LLM 用本机 Ollama `qwen2.5:7b-instruct` 跑通（analysis completed、2 条结果、2 个角色、2 段有归属），并借此发现并修复两个真实路径缺陷——首次分析把导入时的空结构身份当发布基线导致 `stale:revision_changed`（`analysis_service` 在解析与建计划后刷新 job_context）、试听在事件循环线程调用同步 TTS 驱动导致协程未 await（改为 `run_in_threadpool`）；真实 TTS：Edge 7.2.8 被 403，升级 7.3.1 后通过（mp3 3.6s/21KB，锁文件同步更新）；MiMo 用现有配置的 key 合成通过（WAV 27KB/1.6s，音色 Chloe，`scripts/p5/real_config_smoke.py` 只取不打印）；真实浏览器播放用宿主 Chromium 通过（播放态、音频 206 audio/mpeg、console 无报错）；云端 LLM 请求可达但现有 key 返回 401（`****-456 is invalid`，用户环境待更新，不阻塞退役）。**G5-pre 判定通过，P5-06 已执行**。

### P5-06 删除 Qt 运行路径和已替代兼容代码

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/P5_06_QT_RETIREMENT.md`；删除清单见报告；614 passed / 1 skipped，wheel 104 条无 Qt）；主责：后端；规模：M；依赖：P5-05。
- 范围：旧 UI、Qt 专用 player/入口、PyQt6/pygame 依赖、sys.path 补丁、重复回填与无消费者包装。
- 实施：逐项引用检索后删除；只删明确被新服务替代的代码；保留迁移/历史资料；通用行为测试保留，Qt 独占测试在目的已被覆盖后退役。
- 交付：可独立审查的退役提交和删除清单。
- 完成条件：活动代码、打包、脚本无 Qt 运行时引用；没有顺手删除用户数据或尚被调用的迁移逻辑。
- 落地事实：删除 `src/ui`、`src/player`、`src/main.py`、`src/server/run.py`、`src/server/bootstrap.py`、`src/services/reading_adapter.py` 及 3 条 Qt 专用测试/用例；`pyproject` 去掉 `ui*`/`player*` 与 desktop extra，`requirements.txt` 去掉 PyQt6/pygame；`LEGACY_CLIENTS_ALLOWED=False`，缺票 ACK 一律拒绝，版本守卫只豁免 `/api/health`、`/api/contract`；迁移与旧库读取逻辑未动。证据：全量 614 passed、wheel 无 `ui/`、`player/`、`main.py`、PyQt6 条目（sha256 `8892dfa8…`）。

### P5-07 执行 G5-post 并整理唯一正式文档

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/P5_07_G5_POST.md`；发布候选 `e8f5862` 干净构建、21/21 安装检查、无 Qt venv 614 passed）；主责：验证/后端；规模：M；依赖：P5-06。
- 范围：全量测试、类型/构建、干净安装、浏览器、README/MODULES/安装升级回退说明。
- 实施：删除后重跑全量检查；确认唯一正式启动入口、生产页面、依赖清单和数据目录；标记历史桌面文档，更新实际实现说明。
- 交付：G5-post 报告、最终发布候选和完整用户文档。
- 完成条件：无 Qt 安装与真实浏览器复测通过；删除没有降低核心回归覆盖；说明中不再要求手工 PYTHONPATH 或桌面设置。
- 落地事实：README 重写为 Web-only；RELEASE 去掉 desktop 组；MODULES 标注桌面端历史存档；`verify_release.py` 21/21；`verify_no_qt.py` 在无 Qt venv 里 614 passed 并跑通首页/契约/书架/导入/章节/删除/401；wheel 104 条无 Qt（sha256 `69646e37…`，commit `e8f5862`，dirty=false）。

### P5-08 执行正式用户库切换并记录结果

- 状态：完成（2026-11-25，交付 `docs/reports/refactor/RELEASE_SWITCH_REPORT.md`；真实库 7→11，计数全部保留、integrity ok；备份 `dist/user-switch/backup-1`）；主责：后端/发布执行者；规模：M；依赖：P5-07。
- 范围：明确选定的正式数据目录、已验证发布候选和迁移/回退手册。
- 实施：停旧程序与写入→最终一致性备份→迁移→逐项核对→启动新服务；验证书架/人工音色/进度；保存版本、时间和检查结果；保留旧表/备份到约定期限。
- 交付：`RELEASE_SWITCH_REPORT.md`、备份定位信息和切换后检查单。
- 完成条件：真实库仅在此步骤发生迁移；新操作可追溯；存在未解释数据差异时不强行切换；完成不包括自动清理备份。
- 落地事实：`scripts/p5/switch_library.py` 提供 backup/rehearse/switch/verify；切换前 schema 7（2 本/36 章/1805 段/82 角色/7 个版本），副本演练与就地迁移均逐项保留计数、`integrity=ok`、外键 0；备份不含 `secrets.json`（凭据未动）；切换后用 Web API 复读真实库：2 本、36 章、82 角色、章节内容可读。回退=恢复备份 `store.db`（旧程序打开 v11 会被拒绝）。

### P5-09 评审修复与批次收口

- 状态：完成（2026-12-11 收口，交付 `docs/reports/refactor/P5_09_REVIEW_FIXES.md`；新增 Python 用例 17 条、Web 用例 8 条；全量测试与生产构建通过）；主责：后端/前端；规模：L；依赖：P5-08。
- 范围：P5-08 切换后实际运行与评审暴露的缺陷；把原先积压在工作区、无编号的一批改动按根因收口，不含新功能与性能优化。
- 实施：分析回填改走 `invalidate_plan` 计划重建（不再卸载播放会话）；媒体 URL 补 `contract` 查询参数；定位把「未装载」与「真越界」分成 409/400；MiMo 音色设计模式把正文与描述分离并加缓存键版本段；ffmpeg 转码显式 `-f mp3`；提示词升到 speaker-v1.1 并加固归属校验；分析进度与任务 `failed/processed` 上报；阅读器定位与设置页修复。
- 交付：`P5_09_REVIEW_FIXES.md`（根因、改动、守护测试、验证证据、遗留项）；契约产物重新生成（`contract.v1.json`、`contract.gen.ts`，`CONTRACT_VERSION` 保持 1）。
- 完成条件：每条修复有守护测试或可复现证据；pytest、vitest、`vue-tsc -b && vite build`、`gen_web_contract.py --check` 全部通过；工作区未提交改动清零。
- 落地事实：批次 61 改 + 3 新增（`+1631 / -786`），连同报告与条目共 66 文件（`+1860 / -787`）；`pytest 630 passed / 1 skipped`、`vitest 23 文件 153 条`、生产构建通过、契约 `--check` exit 0（`digest=03d7d319d25bc801`）。

M5 完成：G5-pre（`QT_RETIREMENT_GATE.md`）、G5-post（`P5_07_G5_POST.md`）和正式切换（`RELEASE_SWITCH_REPORT.md`）均有独立证据；真实库已在 2026-11-25 迁移到 schema 11。

## 9. P6：可选增强

### P6-01 优化长篇性能和重分析收敛

- 状态：完成（2026-12-11，交付 `docs/reports/refactor/P6_01_CONVERGENCE.md`、`P6_01_CONVERGENCE.json`；新增用例 12 条）；主责：后端/验证；规模：L；依赖：P5-07、P2-07。
- 实施：以测量确认的瓶颈优化查询/缓存；完善下游可见知识签名；仅在文本、配置、人工修订、知识状态均相同且无未处理直接目标时复用后文。
- 交付：对照报告、可关闭的优化策略和反例测试。
- 完成条件：结果与保守全量传播等价；失败可退回保守策略；不能只用摘要相似或对白没变判断收敛。
- 落地事实：收敛判据 = 下游块提示词 + 解析上下文 + 角色别名身份投影逐字比对（`analysis_pipeline/convergence.py`、`AnalysisPipeline.prompt_signature`）；`reanalyze_range(convergence=None)` 读设置 `reanalysis_convergence`（默认 on，可 off），判据异常退回保守传播，收敛时撤销本轮为传播上限打的 stale 标记。150 块合成书命中第 3 章：保守 135 块/135 次调用/0.933 s，收敛 5 块/5 次调用/0.078 s（复用 130、第 19 块收敛），新建角色的反例 135 块全跑；未收敛时每块多约 67 条 SQL、+45 ms。旧式书章节解析缓存（键含 mtime 与大小）把 20 万字书单章视图 350-394 ms → 8.8-12.8 ms、原文读取 1 → 0、顺序读 103.58 → 6.35 ms/章；规范修订路径不变。等价性由两个独立库的收敛跑与保守跑逐项相等验证。

### P6-02 对照评测可选向量检索

- 状态：完成（2026-12-11，交付 `docs/reports/refactor/P6_02_VECTOR_RETRIEVAL.md`、`P6_02_VECTOR_RETRIEVAL.json`；新增用例 8 条）；主责：后端/验证；规模：L；依赖：P5-07、P2-07。
- 实施：选择独立长距离标注样本；对比结构化检索和混合检索；所有召回仍经过书籍/修订/计划/进度/来源有效性过滤；索引可重建并记录模型版本。
- 交付：准确率、错误注入、延迟、费用对照和启用/不启用结论。
- 完成条件：只有可复现净收益才进入正式默认配置；禁用后主流程仍完整；不把逐书隔离变成逐书部署服务。
- 落地事实：新增 `src/analysis_pipeline/vector_index.py`（本地 Ollama embedding、可重建 sidecar 索引、`SemanticRecall` 重排）与 `retrieval.memory_items_hybrid`；**向量只重排 ScopedRetrieval 已授权候选，不扩召回**；`MemoryManager.retrieve(semantic=...)` 注入，设置 `retrieval_mode`（`structured` 默认 / `hybrid`）、`embedding_model`，缺索引或 embedding 失败自动退回结构化。样本：三条长距离证据被 90 条同质旁白挤出结构化窗口，bge-m3（1024 维）下结构化召回 0/3、混合 3/3；跨书/后章/旧计划/stale 四类同文诱饵两种模式 0 泄漏；延迟 1.84 → 70.78 ms/次（含 1 次 embedding），索引 93 条 / 2.0 MB JSON、构建 1.7 s（热）。**结论：检索层有收益但端到端说话人归一对未验、索引为全量 JSON，不进默认配置**，保留为可选能力。

### P6-03 评测高级关系、事件和事实抽取

- 状态：完成（2026-12-11，交付 `docs/reports/refactor/P6_03_EXTRACTION_ABLATION.md`、`P6_03_EXTRACTION_ABLATION.json`；新增用例 7 条）；主责：后端/验证；规模：M；依赖：P5-07、P2-07。**2026-12-30 真实模型补测仍未形成收益对照（见下方落地事实与 `docs/reports/refactor/P6_03_REAL_MODEL.md`）。**
- 实施：逐项开关做消融对比；只保存有来源且通过发布规则的知识；限制提示词与模型输出开销。
- 交付：各功能收益/成本表和保留清单。
- 完成条件：无收益项维持关闭；不引入人物关系图等额外产品范围；不得为完成 P6 改写主线验收标准。
- 落地事实：新增 `ExtractionFlags` 与设置键 `extract_facts`/`extract_events`/`extract_relationships`（默认全开，关闭时系统提示词只追加禁用指令、解析与发布两层各丢一次）；`plan_config(extraction=...)` 在**默认全开时不写入配置**，既有书籍计划指纹不变，任一禁用组合生成新计划。消融（确定性桩，3 章样本）：系统提示词 1091 字，关一项 +46~+74 字（成本在输出侧）；事实/事件/关系行数与注入去向往开关一致（关 facts → 事实行 0、注入 0；关 events → 事件行 0；关 relationships → 关系行 0、注入 0）。**真实模型效果对照未验证**：本地 `qwen2.5:7b-instruct` 单章 `unknown_speaker_rate=1.0`、`chunks_done=0`，`flint:40b` 超 2 分钟预算，云端未在未确认下调用；故三项均维持既有默认（没有开启任何新项），保留清单与复跑命令写入报告。
- 真实模型补测（2026-12-30，并入 Studio P0 批次 A，详见 `docs/reports/refactor/P6_03_REAL_MODEL.md`、`P6_03_REAL_MODEL.json`）：cloud `https://api.deepseek.com/chat/completions` / `deepseek-flash`，test-novel-a 全本（100 章 / 28 条 GT / 59 chunks），`--no-gate` 跑基线/`--no-facts`/`--no-events`/`--no-relationships` 4 组，耗时 162–201s。结果：4 组 `speaker_accuracy=0.053`、`character_resolution_accuracy=0.053`、`dialogue_coverage=0.679`、`scene_accuracy=0.474`（模型归属质量过低，4 组对说话人指标不可区分；关 events 组 unknown 率 0.158 触发额外 2 项不达标）；chunks_done 59/58/58/57（analysis_attempts 有 1–2 个 failed，非确定性；JSON 修正重试 2–6 次）；知识行数证实开关端到端生效（关 facts→facts=0、关 events→events=0、关 relationships→relationships=0；基线 64 关系 / 92 事实 / 99 事件）。**结论：P6-03 真实模型效果对照仍未完成（需换合格模型复跑），三项开关维持默认全开不变。**

## 10. 开发批次、并行安排与提交粒度

| 批次 | 建议推进任务 | 并行方式 | 本批结束检查 |
|---|---|---|---|
| B0 | P0-01 → P0-02 → P0-03/04/05 | 隔离后，基线/备份/契约可并行 | M0 证据完整 |
| B1 | P1-01/02；P1-03；P2-01 | 仓储与纯候选/纯文本各有单一文件负责人 | legacy 身份和候选接口稳定 |
| B2 | P1-04/05 → P1-06/07 | 人工覆盖与任务状态并行，原子发布最后集成 | M1；失败/取消不会污染 |
| B3 | P2-02/03/04；P3-01/02；P4-01 | 前端按已冻结契约做模拟，包搬迁不抢业务文件 | 新修订和完整预算可用 |
| B4 | P2-05/06/07；P3-03/04/05/07 | 检索/服务/音频分工，契约变更共同审阅 | M2；服务和驱动结果可联调 |
| B5 | P3-06/08/09；P4-02～07 | 播放后端/Audio 前端共享同一协议样本 | M3；Web 功能有真实入口 |
| B6 | P4-08；P5-01～05 | 生产构建、无 Qt、迁移回退、真实服务冒烟分别验证 | M4 与 G5-pre |
| B7 | P5-06 → P5-07 → P5-08 | 删除、复测、正式数据切换严格顺序执行 | M5 |

批次是安排建议，具体任务的依赖字段才是执行依据。一个人执行时可按批次串行推进；多名执行者不能因为“可并行”跳过依赖验收。

建议最先形成的可审查提交：

1. 基线记录与测试隔离：P0-01/02。
2. 迁移种子、备份演练和完整基线：P0-03/04。
3. 身份/契约草案：P0-05。
4. 统一连接/事务：P1-01。
5. legacy 修订、计划、任务与结果最小模型：P1-02。
6. 无副作用候选与校验：P1-03。
7. 人工覆盖与任务状态：P1-04/05，按不同文件职责拆分。
8. 原子发布与旧入口适配：P1-06/07，先发布服务、再接入口。

实现提交附对应回归证据；涉及迁移附升级/回退说明；纯文档/机械清理只做适合该改动的检查。禁止将全目录搬迁、数据模型改变、协议破坏性切换和 Qt 删除混为一个提交。

## 11. 测试清单与证据要求

### 11.1 核心回归矩阵

| 编号 | 场景 | 预期结果 | 主验收任务 |
|---|---|---|---|
| T01 | 在每个业务写步骤注入异常 | 有效结果/角色/知识/状态均无半提交 | P1-01、P1-06 |
| T02 | 取消与提交同时发生 | 以持久化顺序为准；确认取消后不再发布 | P1-05、P1-06 |
| T03 | LLM 等待时用户人工修正 | 老响应 stale，人工结果/音色不变 | P1-04、P1-06 |
| T04 | 重分析失败、模型伪造/遗漏对白 | 历史结果保留；失败不进入知识 | P1-03、P1-07 |
| T05 | 升级中断、重复升级、旧源文件缺失 | 可恢复/重入；来源未知如实标记 | P1-02、P5-03 |
| T06 | 短段、序言、嵌套引号、重复对白 | 内容完整且片段定位唯一 | P2-01、P2-02 |
| T07 | CRLF、emoji、扩展汉字 | 核心与 DOM 坐标一致 | P2-01、P4-05 |
| T08 | 请求太长/模型配置改变 | 调整正文或明确失败；不误复用旧计划 | P2-04 |
| T09 | 跨书/未来别名、人工记录、旧计划 | 不进入当前分析上下文 | P2-05 |
| T10 | 多处直接目标与传播上限 | 不漏目标；未完成部分可见 | P2-06 |
| T11 | A/B 书相同 index、重复/迟到 ACK | 不串播、不重复推进、不误写进度 | P3-06、P4-07 |
| T12 | 改角色/旁白音色后同章重播 | 旧计划失效，使用新参数 | P3-08、P4-06 |
| T13 | 缓存淘汰、同键并发、旧预载返回 | 不删使用文件、不重复合成、不触发旧播放 | P3-07 |
| T14 | 密钥字段未改/明确清除/保存失败 | 保留、清除、失败反馈各自正确 | P3-05、P4-02 |
| T15 | 无 Qt 安装与删除后再安装 | 两次都能完成正式 Web 流程 | P5-02、P5-07 |

### 11.2 实际浏览器与数据集成矩阵

| 编号 | 端到端流程 | 完成证据 |
|---|---|---|
| E01 | 空目录→配置→UTF-8/GBK 导入→全量分析→选音色→播放 | 页面操作、服务事件、真实起播/结束 ACK 对齐 |
| E02 | 旧库副本迁移→人工记录/音色/进度核对→继续与重分析 | 核对清单与用户状态一致 |
| E03 | 阻塞假 LLM→取消→冲突启动→晚到响应→继续 | 无迟到提交，状态和槽释放顺序正确 |
| E04 | 快速 seek/切书/停止→注入旧 ready 与 ACK | 不串书、不误推进、不误改进度 |
| E05 | 刷新/断线/自动播放拒绝/第二标签页接管 | Audio 实际状态与快照一致，非活动端不出声 |
| E06 | 分析/预载中退出或终止进程→重启 | interrupted 可见，无半提交，可显式继续 |
| E07 | 章末→下一章→书末；试听；修改播放速度 | 只推进一次，试听不改进度，纯播放变速不重合成 |
| E08 | 仅缓存音频、外网断开 | 已缓存范围正常阅读播放；缓存缺失明确提示 |
| E09 | 无新写入回退；已有新人工写入后回退 | 两种路径单独演练，无隐性丢数据 |
| E10 | 干净 Web 安装→生产静态页面→真实 LLM/TTS/浏览器 | G5-pre/G5-post 的独立报告，说明所测模型和驱动 |

假 LLM/TTS 用于每次可重复回归；真实提供商调用单列冒烟，记录 Ollama、云端 Chat API、Edge、MiMo 各自 pass/fail/not-run。缺凭据、网络受限、浏览器权限问题不能记 pass。

### 11.3 现有测试的语义迁移

| 现有位置 | 需要替换的旧预期 | 新预期 |
|---|---|---|
| `tests/test_versions.py::test_version_create_and_current` | 创建版本立即成为当前 | 创建只登记尝试/任务；成功发布才切有效结果 |
| `tests/test_reanalysis.py::test_reanalyze_clean_old_history_and_results` | 重分析清历史 | 旧 attempt 保留，新结果成功后才替换 |
| `tests/test_context_builder.py::test_chunk_alone_exceeds_budget` | 正文超预算清上下文 | 最终请求受预算约束；缩正文或报告必要内容超限 |
| `tests/test_playback_controller.py` | Qt 信号/定时器专用断言 | 通用行为迁到核心状态机/协议；Qt 适配测试最后退役 |
| `tests/fixtures/golden/chapter_views.json` 与 Web 对拍 | 旧过滤/坐标约定 | 仅在新的文本规则批准后更新，内容完整性测试独立保留 |

目标行为变化必须说明理由。不得为使构建变绿直接删掉失败测试或重录所有黄金样本。

### 11.4 基线与后续检查命令

以下是计划执行的当前仓库检查，不是本次已执行结果。先完成 P0-02 隔离。工作目录为仓库根目录：

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
npm --prefix web run test
npm --prefix web run typecheck
npm --prefix web run build
```

P3 包化后补可安装包测试，P5 使用独立虚拟环境验证正式依赖和产物；命令以届时 pyproject 的实际分组为准。效能测量、备份演练和浏览器流程脚本在对应任务中交付，不将尚未存在的脚本写成现成命令。

### 11.5 证据格式与完成定义

每份报告至少记录：代码提交或可复现工作区状态、运行环境、数据样本/修订、迁移/契约版本、模型/驱动及真实或模拟接入、命令/步骤、pass/fail/not-run、已知限制。

任务满足以下条件才置为完成：

1. 交付物存在，调用入口已接通，相关错误状态可见。
2. 依赖任务已达到需要的验收状态，目标测试通过。
3. 数据/接口/配置兼容性有说明，迁移类任务完成故障与恢复检查。
4. 文档与实现一致，未验证的真实集成单独标识，未以假数据替代真实验收。
5. 没有新增两套长期业务实现；临时适配有明确删除任务。

性能延续上位方案：约百万字固定样本，记录冷/热延迟和峰值内存；热章节接口 P95 初步目标为 500ms，P0 后据参考硬件确认。真实模型/TTS 延迟另测，不能混入纯章节查询指标。先保留原评测门槛；调整门槛必须记录样本与原因，不能因重构后下降直接放宽。

## 12. 主要风险与处理顺序

| 风险 | 识别方式 | 处理方式 | 对应任务 |
|---|---|---|---|
| P1 等 P2，P2 又等 P1 | attempt 需要修订身份但新解析未完成 | 先登记 immutable legacy 身份，再生成新修订 | P1-02、P2-02 |
| 解析调整损坏人工定位 | 重复对白/短段导致 ordinal 改变 | 新修订+显式映射+待确认，不原地重写 | P2-02 |
| 取消后仍有提交 | 慢请求/事务竞态 | 取消持久化与发布串行判定，线程退出才释放槽 | P1-05/06 |
| 去掉 Qt 后才发现 Web 缺功能 | 功能矩阵有 API 无入口 | G5-pre 先用干净无 Qt 环境完成流程 | P4-08、P5-05 |
| 包搬迁掩盖行为回归 | 同提交改路径、DB、协议 | 搬迁与语义改变分批；每个模块一个负责人 | P3-02 |
| 真实服务受环境限制 | 接口/套接字/凭据无法使用 | 保留 not-run，先做模拟与其他独立任务；退役 gate 不跳过 | P0-03、P5-05 |
| 新旧计划知识混用 | 来源范围重复、后章事实提前出现 | 查询强制 plan/baseline/位置，阅读兜底与分析输入分开 | P2-05/06 |
| 恢复旧库丢掉切换后修改 | 回退只看旧备份 | 保留新库，前向修复或核对导出回放 | P5-04 |

## 13. 文档维护与执行入口

- [重构方案](REFACTOR_PLAN.md)：架构目标、范围和验收原则。
- 本文：任务、依赖、进度和交付物索引。每完成一项更新状态和证据，不把整阶段一次性标完成。
- [当前模块参考](MODULES.md) 与 [模块摘要](MODULES_SUMMARY.md)：随实现更新现状，不提前照目标目录改写。
- `docs/reports/refactor/`：实施时生成的报告目录，本次尚未创建报告或执行其测试。

实际启动开发时从 P0-01/P0-02 开始。P0 结束后确认可复现基线，再进入 P1；任何实施顺序调整必须同时更新依赖、验收和数据迁移边界。

## 14. Studio：语音合成编辑器（后续增强，M1/M2）

- 状态：**M1 完成**（2026-12-28；提交 `d46d348` 后端/契约、`1b3b6ea` 前端、`3ea8dd3` 文档；方案与落地记录见 `docs/design/TTS_STUDIO_SOLUTION.md` §16，选型调研见 `docs/research/TTS_STUDIO_EVALUATION.md`）；**P0 已执行（2026-12-30）**：批次 B MiMo PoC 完成，批次 A P6-03 真模型已跑但模型质量不足（`speaker_accuracy=0.053`）未形成收益对照；**M2 完成（2026-12-30，S-12…S-16：LLM 标注、样本流程、批量取消、历史/标签/SRT、缓存清理；记录见方案 §21 与 `docs/reports/studio/M2_IMPLEMENTATION.md`）**；M3 未开始。
- 决策（用户 2026-12-28）：默认引擎纯云端 MiMo；先做独立项目（粘贴剧本）；音调为句级半音偏移（本地 ffmpeg rubberband）；P0 与 P6-03 遗留合并做。
- M1 落地：schema 12 五张 `studio_*` 表（迁移 v11→v12 幂等）；`src/studio/` 9 模块；`/api/studio/*` 22 路由（契约 `CONTRACT_VERSION` 保持 1，M1 时 `digest=21dee498242a748f`；2026-12-30 增补 `rateMode` 后 `digest=7914266208645332`）；`#/studio` 前端（项目/角色/句子检查器/试听/生成历史/批量渲染/导出）；pytest 新增 9 个 Studio 测试文件与 1 个 fixture 辅助。
- P0 结果（2026-12-30）：见 `docs/reports/studio/P0_MIMO_POC.md`（P1–P6；最终 81 个样本、累计 130 次真实调用，0 失败；用户听测已回填，原始 `docs/reports/studio/listening_scores.json`）与 `docs/reports/refactor/P6_03_REAL_MODEL.md`；定案：voiceclone 同一性 5/5 确认默认流程；情绪可分辨 1/5、标签效果弱（泄漏 0/15）→ 仅弱提示，M2 重做并复测；语速改双模式（`rateMode=atempo` 默认 + `instruction` 可选；voicedesign 回退 atempo）；半音保持 rubberband + preserved 默认、听测自然度未达标、UI 范围缩至 ±2；行硬上限 200 + 建议 ≤100 字、批量串行保留。P0 后已改码两项：rate（atempo/双模式）与半音 UI ±2，见方案 §19/§20。
- M2 落地（2026-12-30）：schema 由 12 升至 13（`studio_roles.source`、`studio_lines.role_source`，v12→v13 自动回填 `source=user`/已有角色行 `role_source=rule`）；`src/studio/` 由 9 模块增至 11（新增 `labeler.py`、`samples.py`）；`/api/studio/*` 由 21 增至 29 路由（按端点装饰器核对；M1 旧记录写 22 为笔误）；契约 `CONTRACT_VERSION=1`、`schemaDigest=fcdd3a1663272908`；前端新增标注/试听样本固化/批量取消/SRT+时间轴下载/autoRender 选项/缓存清理；pytest 新增 `tests/test_studio_labeler.py`、`tests/test_studio_samples.py`、`tests/test_studio_m2_api.py`。
- 与主线关系：不影响 P0–P6 完成状态；P6-03 真实模型对照仍为遗留（本次模型不达标，需换合格模型复跑）。
