# Studio M2 实施记录（S-12…S-16）

日期：2026-12-30
范围：在 M1 独立配音工作台上补齐 LLM 标注、角色音色样本流程、批量任务取消、历史/行内标签/SRT/时间轴导出完善、缓存清理与错误路径收口。不改既有阅读器/分析/播放链路与 SSE 契约。

## 1. 数据与迁移（schema 13）

- `src/storage/migrations.py`：`CURRENT_VERSION=13`，新增 `_migrate_v13(conn)`：
  - `studio_roles` 增 `source TEXT NOT NULL DEFAULT 'user'`（`user` / `llm`）；
  - `studio_lines` 增 `role_source TEXT NOT NULL DEFAULT ''`（`''` / `rule` / `manual` / `llm`）；
  - 回填：已有 `role_id` 的旧行 `role_source='rule'`，无角色行保持空串；旧角色 `source='user'`；
  - 仍保持只增不改；`migrate()` 在 `version < 13` 调用，旧库（含 v11 直接升级）会依次跑 v12/v13。
- `src/studio/store.py`：`_ROLE_FIELDS` 增 `source`、`_LINE_FIELDS` 增 `role_source`；创建角色/行写入默认值；`source` 仍由 `StudioRole` DTO 以默认值向后兼容。
- 服务层来源语义：旁白行创建/切句为 `rule`；`_assign_by_rules` 规则绑定写 `rule`；人工 PATCH `roleId` 写 `manual`（清空角色写 `''`）；LLM 标注写 `llm`；删除角色后影响行 `role_source=''` 且已生成行 stale。

## 2. S-12 LLM 标注（`src/studio/labeler.py`）

- 复用 `analysis_pipeline.analyzer.make_llm_caller(settings)`，设置键 `llm_mode` / `llm_endpoint` / `llm_api_key` / `llm_model`；`cloud` 模式缺 endpoint/key 时直接 400 提示，不发起请求；无 API key 写入日志/响应。
- 每批 ≤40 句；请求内容为 JSON：`roles`（名称/别名/模式/描述片段）、`emotionTags`（已知词表）、`lines`（`id/kind/text/currentRole/contextBefore/contextAfter`）；system prompt 要求严格 JSON 数组、不得编造 id、0–3 个情绪标签。
- 返回校验与清洗：
  - 非数组/解析失败/调用异常 → `StudioProviderError`（端点 502 `provider_unavailable`），**整次不写任何角色或行**（所有批次先收集，全部成功后在单事务统一落库）；
  - 未知行 id 丢弃；未知角色名（≤40 字）自动创建角色（`source='llm'`、预设音色冰糖、配色轮转、项目内最多 32 个自动角色）；
  - 别名按名称/别名不区分大小写归一；情绪支持字符串或列表，拆分隔符、去重、截断 16 字、最多 3 个；空标签不覆盖既有情绪；
  - 保护：`locked=1` 行不发送/不修改（返回 `skippedLocked` 计数）；`role_source='manual'` 行不改角色；旁白行不改角色；角色来源为 rule/llm/空的行可由 LLM 改派；仅实际变化才计入 `updated`，已生成行标 stale 并清 error；
  - 请求 `lineIds` 中不存在的行写入 `failed[]`（`{lineId, reason}`）；全部被锁定时报 400。
- 契约与 API：`POST /api/studio/projects/{project_id}/label`（body `{lineIds?}` → `{updated, createdRoles[], failed[], skippedLocked}`）；DTO：`StudioLabelBody`/`StudioLabelFailure`/`StudioLabelResult`；`StudioRole.source`、`StudioLine.roleSource` 默认值兼容旧客户端。
- 前端：编辑器顶栏「AI 分角色标情绪」按钮（说明会调用已配置 LLM、产生费用）、结果摘要（`#label-result`）；`stores/studio.ts::labelProject` 落盘前 flush 参数并刷新项目；角色列表显示 AI 徽标。

## 3. S-13 角色音色样本（`src/studio/samples.py`）

- 通用：
  - 候选样本存 `studio/voices/_candidates/<sampleId>.wav` + 同名 `.json` 元数据（roleId/projectId/source/durationMs/createdAt/filename）；sampleId 为 uuid4 hex 并正则校验；
  - 音频统一 24 kHz mono s16le WAV；已是标准 WAV 不调用 ffmpeg；非标准/MP3 用 ffmpeg 转码（`-ar 24000 -ac 1 -c:a pcm_s16le`）；
  - 固化写 `studio/voices/<projectId>/<roleId>.wav`（先写 `.tmp` 再 replace），返回相对路径与 sha256；删除角色/项目清理候选。
- `POST /roles/{role_id}/design-samples`（body `{count?: 1..5 = 3, text?: ≤200}`）：
  - 需要角色 `voice_description` 非空；调用 MiMo `mimo-v2.5-tts-voicedesign`，默认试听文本「这是一段用于固定音色的试听文本，请用自然、清晰的语气朗读。」；
  - 逐个生成候选并校验 WAV/大小 ≤7.4MB/时长 0.05–30s；任一失败清理本次已生成候选并抛 502；
  - 返回 `{roleId, samples:[{sampleId, audioUrl, durationMs}]}`。
- `POST /roles/{role_id}/upload-sample`（body `{dataBase64, filename?}`）：
  - 接受 `data:audio/...;base64,` 前缀或纯 base64；解码后 ≤8MB（base64 字段契约上限 12,000,000 字符）；按魔数识别 WAV/MP3（其他拒绝）；归一后时长 5–30s（越界 400）；返回单个 `StudioSample`。
- `POST /roles/{role_id}/select-sample`（body `{sampleId}`）：
  - 校验候选存在且属于该角色（跨角色/不存在 404）；校验标准 WAV 与大小；写固化石、计算 sha256；
  - 角色切到 `voice_mode=voiceclone`、`voice_id=roleId`，写 `sample_path`/`sample_hash`，保留描述与来源；绑定该角色的已生成行（旁白角色含 `role_id=NULL` 行）标 stale；移除被选候选，返回更新后的 `StudioRole`。
- `GET /samples/{sample_id}/audio`：候选音频二进制（404/路径校验）。
- 保护：`POST /roles` 仍拒绝直接创建 voiceclone（提示先走样本流程）；`PATCH /roles` 改为 voiceclone 时若角色尚无固化样本（sample_path/hash）返回 400；从 clone 切回 preset/voicedesign 时清空 sample_path/hash。
- 前端：角色编辑面板内「角色音色样本」区：
  - 试听文本输入 + 生成试听样本（无描述禁用）；文件上传（WAV/MP3，转 data URI）；候选列表（时长、试听、选用固化）；
  - 编辑克隆角色时保留 `voiceclone` 选项与提示「克隆音色由已固化样本决定」；保存仍走原有 PATCH；`stores/studio.ts` 管理 `roleSamples`/`sampleBusyRoleId` 并在选样后刷新项目与 takes。

## 4. S-14 批量任务取消

- `DELETE /api/studio/jobs/{job_id}`：对活动任务（queued/running）设置 `cancel_requested`；幂等，终态任务原样返回，不存在 404。
- `_run_job` 在每句开始前检查取消标志：当前句跑完后停止，把已有 done/failed/errors 保留，终态 `status='cancelled'`（`StudioJob.status` 增 `cancelled`）。
- 前端：渲染中显示「取消渲染」按钮（说明当前句完成后停止）；store `TERMINAL_JOB_STATES` 增 `cancelled`，`cancelJob` 调用端点并更新任务；完成通知区分取消/成功/失败。
- 批量仍为单线程串行（P0 429 风险控制；并发 2 未启用）。

## 5. S-15 生成历史 / 行内标签 / 时间轴与 SRT / autoRender

- 行内标签：检查器每个标签的位置改为可编辑数字输入（`0..原文长度`，越界裁剪、整数化，并按位置稳定排序）；仍可删除/添加快捷与自定义标签。
- 生成历史：保留试听/选回/删除，新增生成时间显示（`.take-time`）。
- 时间轴/SRT：`exporter.build_srt(timeline)` 由导出时间轴确定性生成 SRT（序号、`HH:MM:SS,mmm` 时间戳、空行分隔）；`GET /api/studio/exports/{export_id}/srt` 下载；`StudioExport` 增 `srtUrl`；前端导出结果同时提供 SRT 与时间轴 JSON（data URI）下载链接。
- `autoRender`：后端已支持 false 时缺失行报 409、锁定 stale 冲突 409（原有 exporter/service 测试）；M2 在 UI 增加「自动生成」复选框并透传 `autoRender`，补充 API 409/成功用例与前端 store/page 测试。

## 6. S-16 缓存清理与错误路径收口

- `DELETE /api/studio/cache`：调用 `CacheManager.clear_cache()` 清理 `cache/studio` 的 wav（跳过 in_use），返回 `{removedFiles, freedBytes}`（统计清理前后文件数与字节差）；不触碰导出、样本与阅读器缓存；前端首页新增「清理合成缓存」按钮与结果提示。
- 删除项目同时清理导出目录、固话样本目录（`studio/voices/<pid>`）与该项目候选样本；删除角色清理该角色候选样本；失败留痕不变：渲染失败写行 `failed` + 截断 error 并保留旧 `audio_key`。
- 上传/样本/标注的所有输入校验均在写盘前完成；部分生成失败会回收本次候选。

## 7. 契约 / 前端 / 测试

- 契约（`CONTRACT_VERSION=1`，只增不改）：
  - 新 DTO：`StudioLabelBody`、`StudioLabelFailure`、`StudioLabelResult`、`StudioSample`、`StudioSamplesResponse`、`StudioDesignSamplesBody`、`StudioSelectSampleBody`、`StudioUploadSampleBody`、`StudioCacheClearResult`；
  - 字段：`StudioRole.source?`、`StudioLine.roleSource?`、`StudioJob.status` 增 `cancelled`、`StudioExport.srtUrl`；
  - 产物重生成：`docs/contracts/schema/contract.v1.json`、`web/src/api/contract.gen.ts`，`schemaDigest=fcdd3a1663272908`；
  - `/api/studio/*` 路由由 21（M1 端点数；旧文档写 22 有误）增至 29 个方法+路径（24 条唯一路径）；二进制豁免新增导出 SRT 与候选样本音频。
- 前端：`api/studio.ts` 新端点类型化封装；`stores/studio.ts` 新状态/动作（标注、样本、取消、缓存清理）；`StudioPage`/`StudioRolesPanel`/`StudioInspector` 上述 UI；既有样式与测试兼容。
- 后端测试新增：
  - `tests/test_studio_labeler.py`（5）：基本标注/人工与锁定保护/新角色创建与情绪清洗/解析失败不写入/lineIds 作用域与全锁定/未配置云端 LLM/调用异常；
  - `tests/test_studio_samples.py`（5）：生成→试音→选样固化→stale→voiceclone 渲染、部分失败清理与参数校验、上传（含 data URI）与选样/跨角色/删除项目清理、非法上传（空/base64/格式/时长/超长）、非标准 WAV 经 ffmpeg 归一（有 ffmpeg 才跑）；
  - `tests/test_studio_m2_api.py`（7）：来源字段与人工保护、标注端点成功/502 不写入、样本端到端与错误路径、SRT 与缓存清理、autoRender=false 409 与开启成功、任务取消与已完成任务幂等；
  - `tests/test_studio_store.py` 更新 schema 13 断言，并新增 v12→v13 回填用例；
  - `tests/test_contracts.py::ROUTE_EXEMPTIONS` 增 2 条；契约模型/文档同步。
- 前端测试新增/更新：store M2 动作 4 条；StudioInspector 标签排序/时长显示；StudioRolesPanel 克隆编辑/AI 徽标/样本生成/试听/选用/上传；StudioPage AI 标注/取消渲染/缓存清理/样本/autoRender/SRT+时间轴链接。前端测试由 201 条增至 213 条（29 文件）。

## 8. 验证（2026-12-30）

| 项 | 命令 | 结果 |
|---|---|---|
| 新增定向 | `pytest tests/test_studio_labeler.py tests/test_studio_samples.py tests/test_studio_m2_api.py -q` | 见 §22（全量后统一记录） |
| Python 全量 | `.venv\Scripts\python.exe -m pytest -q` | 待全量完成回填 |
| 契约 | `.venv\Scripts\python.exe scripts\gen_web_contract.py --check` | exit 0，`version=1 digest=fcdd3a1663272908` |
| 前端类型检查 | `npm --prefix web run typecheck` | exit 0 |
| 前端单测 | `npm --prefix web run test` | 29 文件 / **213 passed** |
| 前端构建 | `npm --prefix web run build` | exit 0（2758 modules，约 4.8s） |

## 9. 边界与遗留

- 情绪/行内标签的**听感提升**尚未重新真实调用听测：M2 只完成 LLM 标注与人工保护、行内标签位置编辑；P0 的「情绪可分辨 1/5、标签弱」结论仍成立，后续需按 §18.3 做情绪化提示/样本与 ASR 复测。
- 批量并发 2 未启用（保持串行 + 取消）；任务仍为进程内内存态（重启不恢复，按行状态重跑）。
- 上传样本时长以 ffmpeg 归一后 WAV 帧数计算（未引入 ffprobe/mutagen）；MP3 上传需本机有 ffmpeg。
- LLM 标注不返回 usage/费用统计（仅 UI 费用提示）；同步请求，长剧本分批串行。
- 真实账号/真实 MiMo/真实 LLM 的端到端 M2 冒烟未跑（默认测试全 mock，不触网）；P6-03 换合格模型复跑仍为遗留。
