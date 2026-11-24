# P3-01 契约冻结报告（HTTP/SSE + 前端类型）

> 生成：2026-11-22 18:00（Asia/Shanghai）。基线 HEAD：`6e5797a`（P2-01）。
> 本轮改动未提交；本文只写可复核的事实与被跑过的命令，未执行项单列在 §6。

## 1. 结论

`P3-01` 的四条完成条件逐条落地：

| 完成条件 | 落地方式 | 证据 |
|---|---|---|
| 前端可独立使用 fixture 开发 | `docs/contracts/fixtures/` 覆盖成功/未知/partial/cancelling/cancelled/interrupted/stale/失败；类型由同一份 schema 生成 | `tests/test_contracts.py::test_fixtures_*`、`test_analysis_status_matches_model_and_fixtures` |
| 新增字段兼容 | pydantic 模型只增字段；TS 由生成器输出；事件载荷字段可选性区分「线上必有」与「按需携带」 | `contract.v1.json` 与 `contract.gen.ts` 同源生成 |
| 破坏性变更明确拒绝旧客户端 | 请求头 `X-Contract-Version` / SSE 查询参数 `contract`，不匹配在进入端点前 409 `contract_mismatch` | `test_contract_version_negotiation` |
| 业务状态不再靠字典与 `as never` | 端点全部声明 `response_model`；SSE 事件名→载荷类型表；前端 `as never` 清零 | `test_every_api_route_declares_response_model`、`test_web_sources_have_no_as_never` |

## 2. 单一事实来源与生成链路

```text
src/server/contracts/*.py（pydantic v2）
  ├─ contract_schema() ──▶ docs/contracts/schema/contract.v1.json
  └─ gen_web_contract.py ─▶ web/src/api/contract.gen.ts ─▶ web/src/api/types.ts（只再导出）
```

- `contracts/version.py`：`CONTRACT_VERSION=1`、`X-Contract-Version`、`contract` 查询参数、
  `LEGACY_CLIENTS_ALLOWED=True`（过渡窗口；P5-06 后置 False 即缺省拒绝）。
- `contracts/errors.py`：`ErrorCode` 九码 + HTTP 映射 + `retryable` 表 + 四个统一处理器；
  非 2xx 响应体为 `{code,message,retryable,entityId,detail}`（`detail` 为旧客户端兼容键）。
- `contracts/events.py`：`SseEventPayloads` 字段即事件名（17 个），`EVENT_MODELS` 由其派生；
  生成到 TS 后是 `EventPayloadMap` / `EventName`，前端 `openEventStream` 按事件名绑定 data。
- `contracts/document.py`：把 catalog/analysis/playback/settings/events 五组聚成根文档，
  `schema_digest()`（$defs 稳定哈希，16 位十六进制，随模型变化）写进 TS 头部并由
  `GET /api/contract` 回给客户端自检。
- 重新生成：`python scripts/gen_web_contract.py`；只校验：`--check`。

## 3. 本轮冻结的线上形状（按组）

| 组 | 端点 | DTO |
|---|---|---|
| 阅读/纠错 | `/api/books*`、`/api/books/{id}/chapters*`、`/api/books/{id}/characters*`、`/api/books/{id}/segments/*/speaker` | `Book`、`ChapterListResponse`、`ChapterView`（段落/段内坐标/chunk 音色）、`Character`（`SELECT *` 全列）、`OkResponse`、`PositionBody`、`VoiceBody`、`AssignSpeakerBody` |
| 任务 | `/api/analysis/start|reanalyze|cancel|status` | `AnalysisStatus`（`state` 旧 5 态 + `phase` 全生命周期）、`AnalysisStartResponse`、`StartAnalysisBody`、`ReanalyzeBody` |
| 播放 | `/api/playback/*`、`/api/playback/ack/*`、`/api/playback/state` | `PlaybackSnapshot`、6 个请求体、`OkResponse`；事件 `play`/`buffering`/`ready`/`chunk_changed`/`progress_updated`/`state_changed`/`playback_error` |
| 设置/音色 | `/api/settings*`、`/api/voices*`、`/api/cache/*` | `SettingsView`（键值字典）、`SettingsBody`、`LlmTestResponse`、`VoiceDriversResponse`、`DriverVoicesResponse`、`CacheInfo`、`CacheClearResponse` |
| 元信息 | `/api/health`、`/api/contract` | `HealthResponse`、`ContractInfo` |

豁免（不返回 JSON 实体，已在测试白名单里显式列出）：`/api/events`（SSE 流）、
`/api/audio/books/{book_id}/chapters/{chapter_index}/chunks/{index}`（就绪回文件、
未就绪 404 `{"pending":true}`）。

## 4. 行为变化与兼容性

1. `GET/PUT /api/settings`、各写端点的响应体多出字段时不再被字典悄悄吞掉/改写：值由
   `response_model` 校验，形状错误直接报服务端错误而不是把脏数据发给前端。
2. 所有 HTTP 错误体新增 `code/message/retryable/entityId`，并保留同值 `detail`：
   旧前端（只读 `detail`）行为不变。
3. `PUT /api/books/{id}/characters/{cid}/voice` 在角色行读不回时由「返回 `{id}` 兜底」
   改为 404（`Character` 是完整 DTO，兜底对象不符合契约）。
4. SPA 兜底 404 与 `api/` 前缀 404 改为同一错误信封。
5. 一切 `/api/*` 请求都会先过版本守卫：不带版本头的老客户端仍放行
   （`LEGACY_CLIENTS_ALLOWED`），带不兼容版本头则 409。

## 5. 验证命令与结果

```powershell
# 契约产物一致性（等价于测试里的 artefact 检查）
.\\.venv\\Scripts\\python.exe scripts/gen_web_contract.py --check
# → 契约产物一致（version=1 digest=...）

# 后端全量
.\\.venv\\Scripts\\python.exe -m pytest -q
# → 445 passed in 162.04s（其中 tests/test_contracts.py 17 条）

# 前端类型
cd web; .\\node_modules\\.bin\\vue-tsc.cmd --noEmit -p tsconfig.app.json
# → exit 0，无输出
```

未执行：`npm run test`（Vitest）。本机沙箱下 Vite 加载配置要用 esbuild 子进程
（`spawn EPERM`），需一次性放宽权限才能跑；因此**前端单测在本轮记为未执行**，
不以后端结果代替。现有用例 `web/src/reader/model.test.ts` 只消费 `ChapterView`/
`Paragraph` 类型与黄金 JSON，本轮未改其字段语义。

## 6. 本轮不纳入（按计划留待后续任务）

- settings 键白名单、patch 语义、密钥 retain/set/clear 分离 → **P3-05**（`settings_patch.v1.json` 仍是草案）。
- 播放四标识（`sessionId/generation/playRequestId/audioChunkId`）、ACK 幂等、单活动标签页 → **P3-06**（`playback_instruction.v1.json` 仍是草案）。
- 播放计划失效、任务事件带 `job_id` 的前端丢弃策略 → **P3-08**。
- `Book` 增加 `revisionId`/`analysisVersionId`、按修订的统一 DTO → **P3-03**。
- 页面按 `phase` 展示、错误码分流与重试按钮 → **P4-01**。

## 7. 风险与后续动作

| 项 | 说明 | 下一步 |
|---|---|---|
| `SettingsView` 仍是键值字典 | 服务端此刻没有键白名单，硬编码字段集等于发明契约 | P3-05 收紧并升版本（只增字段则不用升） |
| SSE 事件没有逐条版本号 | 版本是连接级（URL 参数）+ `/api/contract`；跨版本混连由守卫挡住 | 若 P3-06 需要逐事件代次，在载荷里加 `generation`（已预留字段位） |
| 本机沙箱限制 | 子进程不能写仓库子目录、不能 spawn 管道（esbuild） | 生成产物用 `--out` + 文件工具搬运；前端单测待一次性放宽权限后补跑 |
| 生成产物入库 | schema 44 KB、TS 7.6 KB 进仓库，diff 噪声可控 | 保持入库：契约评审需要可读 diff |
