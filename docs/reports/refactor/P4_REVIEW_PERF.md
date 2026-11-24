# P4 复核：代码审查与读侧性能优化

日期：2026-11-25。范围：P4-01—P4-08 的 Web 前端，以及 P4 直接依赖的后端读侧（导入 / 章节读取 / 播放协议 / 契约）。
上位计划：[开发计划](../../DEVELOPMENT_PLAN.md)；方案：[重构方案](../../REFACTOR_PLAN.md)；契约：[跨端契约](../../contracts/REFACTOR_CONTRACTS.md)。

本轮是「先测量、再修改」的复核：只改有证据的缺陷与瓶颈，每条修复都带回归测试；没有验证到的地方单列 not-run。

## 1. 结论

- **读侧性能是这轮最大的问题**：新导入的书在分析之前没有规范修订，读侧每次章节查询都重新打开并解析整本 TXT——21.8 MB / 11.14M 字小说实测 **~4.0 s/章**。改为导入时登记规范读侧修订后，同书单章 **13.8 ms（热）/ 80.8 ms（冷）**，章节列表 **11.3 ms**。
- 规范修订全文此前每次章节查询都重读一遍（11.14M 字实测 66 ms，占单章视图 81 ms 的八成）；加进程内 LRU 后单章 **81 ms → 13.8 ms**。
- 审查发现 3 个中等缺陷、3 个低危/顺手修复项，全部修复并带测试。其中「单活动标签页」此前实际不成立：两个标签页共用 localStorage 里的客户端 id，服务端认为是同一个客户端，会同时出声且永远不会出现「接管」入口。
- 契约有一次**加字段**变更：`state_changed` 增加 `activeClientId`（版本仍为 1，digest `ce1e67b691f5d46a` → `bd288d5a5b9b8019`），用于接管后让旧标签页静音。
- 验证：pytest **608 passed**；vitest **23 文件 / 145 条**；`vue-tsc -b` 0；生产构建入口 JS **234.53 kB**（gzip 85.77 kB）；真实 Chromium 双标签页复测接管广播。

## 2. 审查发现与处置

| # | 严重度 | 问题 | 证据 | 处置 | 回归测试 |
|---|---|---|---|---|---|
| M1 | 中 | 新导入的书没有规范修订，读侧走 legacy：每次章节查询重解析整本 TXT | 21.8 MB 书：`open_book` 3960 ms、单章视图 3923—4012 ms；同书规范路径 10.5 ms / 82 ms | 导入成功后登记规范读侧修订（失败降级，不回滚书） | `test_import_registers_canonical_reading_revision`、`test_import_survives_revision_registration_failure` |
| M2 | 中 | 客户端 id 存 localStorage：同浏览器两个标签页共用 id，服务端视为同一客户端；「两个标签页不重复出声 / 接管」实际不成立 | `api/client.ts::getClientId` 用 `localStorage`；P4-08 E05 也记录「受浏览器通道限制未做两客户端对比」 | 改 `sessionStorage`（跨刷新保留、按标签页隔离），并清掉旧 localStorage 键 | `client.test.ts`（4 条）、浏览器双标签页复测 |
| M3 | 中 | 接管后旧标签页继续出声：服务端只改 `activeClientId` 不广播，旧标签页无从得知控制权已失效 | `claim_client(takeover=True)` 只换 id + 递增代次，不发事件 | `state_changed` 增加 `activeClientId`；接管后调用 `broadcast_state()`；观察端收到后停止本地音频 | `test_takeover_broadcasts_active_client`、`player.test.ts`（3 条）、真实 Chromium |
| L1 | 低 | 续章时同一章被请求两次：App（`chapters_changed`）与阅读页（跟随播放快照）各发一次 | `App.vue` + `ReaderPage.vue` 各自 `selectChapter(true)` | store 内合并同章 in-flight 请求 | `book.test.ts`（合并用例） |
| L2 | 低 | 章节请求无竞态保护：快速切章/切书时，迟到响应会覆盖较新视图 | `selectChapter` 直接 `await` 后赋值 | 单调序号 + 书 id 守卫；`openBook` 迟到的章节列表不再覆盖新书 | `book.test.ts`（迟到响应、切书用例） |
| L3 | 低 | 导入改慢后仍是 `async def` 里跑同步阻塞工作（6.6 s），会卡住 SSE 心跳与其他请求 | `endpoints/books.py::import_book` | `run_in_threadpool` 执行导入 | 端点测试 + 浏览器导入冒烟 |

观察项（未改，记录在案）：

1. **规范修订存储体积偏大**：21.8 MB 原文 → 规范修订库 144 MB（VACUUM 后 138.5 MB）。`revision_text` 存全文（10.9M 字），`revision_segments` 又存了一遍逐段时间文本（10.9M 字 + 253,856 行 + 两个索引）。属于 P2 存储设计，不在 P4 范围；P5/P6 若要控体积，可去掉 `revision_segments.text`（按 `revision_text` 切片重建）。
2. `pause` / `stop` / `speed` / `volume` 端点不校验活动客户端：UI 对观察端禁用了这些控件，但 API 层任意标签页都能调。本轮未改（不影响验收口径）。
3. 首连也会提示「实时连接已恢复」：`ui.setSseConnected(true)` 在首次连接即触发。纯文案问题，未改。

## 3. 逐条说明

### M1 阅读路径：导入即登记规范修订

改前（`services/book_service.py` 只落盘 + 建行）：

```python
added = self._store.add_book(book_id, title, dest)
...
return self.get_book(book_id)
```

`reading_revision_id` 要等分析开始（`AnalysisService.parse_book` → `sync_canonical_revision`）才会写入；在那之前 `ReaderService.open_book` 走 legacy，每次章节查询都 `load()` + `parse_book_text()` 整本书。

改后：

```python
# P4 性能：导入即登记规范读侧修订……
self._register_reading_revision(book_id, text)

def _register_reading_revision(self, book_id: str, text: str) -> None:
    repo = self._open_repo()
    try:
        if repo is None:
            raise RuntimeError("分析库不可用")
        from text_processor import canonical

        repo.sync_canonical_revision(book_id, canonical.parse(text))
    except Exception:  # 读侧优化失败不能回滚用户的书
        logger.warning("规范读侧修订登记失败，书籍 %s 将按旧修订读取……", book_id, exc_info=True)
    finally:
        self._close_repo(repo)
```

- 用导入时已解码的 `text`，不读第二遍文件；重复导入同一内容幂等（修订 ID 含内容指纹）。
- 登记失败时书仍可读（legacy 路径），前端在书架看到「旧修订」；日志留原因。
- 分析流程不变：`parse_book` 仍会建 legacy 结构并做 legacy→canonical 映射（这一步本来就在分析开始时发生）。

### M2 客户端标识：localStorage → sessionStorage

```ts
// 改前：同浏览器所有标签页共享同一个 id
let id = localStorage.getItem(CLIENT_KEY)
...
// 改后
let id = sessionStorage.getItem(CLIENT_KEY)
if (!id) { ... sessionStorage.setItem(CLIENT_KEY, id); localStorage.removeItem(CLIENT_KEY) }
```

sessionStorage 按标签页隔离、跨刷新保留：刷新后仍是同一个客户端（不丢控制权），新标签页拿到新 id（进入观察态，需要显式接管）。

### M3 接管广播

- 契约：`PlaybackStateEvent` 增加可选 `activeClientId`；服务端 `_emit_state()` 每次都带当前活动客户端。
- 端点：`POST /api/playback/takeover` 在 `claim_client(..., takeover=True)` 之后调用 `session.broadcast_state()`。
- 前端：`state_changed` 更新 `snapshot.activeClientId`；发现自己是观察端就 `engine.stop()` 并清掉待确认指令。`syncEngine()` 与 `play` 事件同样在观察端不起播。

### L1/L2 章节请求

`selectChapter` 现在按 `bookId:chapter:reload` 合并 in-flight 请求，并用单调序号 + 当前书 id 守卫落地条件；`openBook` 先取章节列表，再并行取章节视图与角色（迟到列表不再覆盖新书）。

### L3 导入离开事件循环

```python
return await run_in_threadpool(get_book_service().import_txt, file.filename, raw)
```

## 4. 性能测量

### 4.1 方法与样本

| 项 | 值 |
|---|---|
| 机器/运行环境 | 本机 Windows；仓库 `.venv`（Python 3.11.4）；全程禁网、隔离数据目录 |
| 样本 A（典型） | 真实小说前 650,000 字（1.8 MB，206 章）/ 1,000,000 字（2.76 MB，305 章） |
| 样本 B（压力） | `tests/《修真四万年》（校对版全本）作者：卧牛真人.txt`：21,798,208 B / 11,140,295 字 / 3,278 章 |
| 计时 | `time.perf_counter()`，单次冷测 + 5 次热测取均值；`tracemalloc` 只用于体积，不计入耗时 |
| 前端 | jsdom + 真实 Pinia store：300 段章节、3,278 项章节列表 |

### 4.2 读侧：修改前后（样本 B，同一台机器）

| 指标 | 修改前（legacy） | 修改后（导入即规范修订 + 文本缓存） | 变化 |
|---|---:|---:|---:|
| 导入（一次性） | 2.6 ms | **6,616.7 ms**（解析 4,281.8 + 写结构 1,917.9） | 新增一次解析/落库 |
| `open_book`（每次章节查询都会调用） | 3,960.4 ms | 10.5 ms | ~380× |
| 章节列表 | ≈3,960 ms（= `open_book`） | **11.3 ms** | ~350× |
| 单章视图 · 冷 | 3,923—4,012 ms | **80.8 ms** | ~48× |
| 单章视图 · 热 | 3,923—4,012 ms | **13.8 ms**（5 次：14.1/13.7/13.4/14.1/13.7） | ~290× |
| 规范修订体积 | — | 144 MB（VACUUM 后 138.5 MB） | 见 §2 观察项 1 |

样本 A（典型书，修改后）：

| 样本 | 导入 | 章节列表 | 单章视图（冷/热） | 修订库 |
|---|---:|---:|---:|---:|
| 650k 字 / 1.8 MB / 206 章 | 376.7 ms | 2.3 ms | 8.9 / 4.3 ms | 8.1 MB |
| 1.00M 字 / 2.76 MB / 305 章 | 561.0 ms | 2.5 ms | 11.6 / 4.5 ms | 12.4 MB |

文本缓存的单独贡献（样本 B）：`get_revision_text` 66.0 ms/次 → 缓存命中后 0 次查库；单章视图 81.0 ms → 13.8 ms。缓存按 `(库路径, 修订 ID)` 计，LRU 2，规范修订内容不可变（ID 含内容指纹）。

### 4.3 前端渲染基准（jsdom，300 段 / 301 个 span）

| 指标 | 值 |
|---|---:|
| 章节首屏挂载 | 29.8 ms |
| 逐句更新（`chunk_changed` 重渲染） | 2.0 ms |
| 3278 项章节列表挂载 | 40.2 ms（3278 个 DOM 节点） |
| `buildRuns`（真实章节 3.2—3.8k 字/章） | 0.035—0.050 ms/次 |

结论：本应用的章节是「整章 1—3 段、3—4k 字」，前端渲染不是瓶颈，本轮**没有**改渲染路径（避免无证据的优化）。若以后出现「几百段」的书，再考虑 run 缓存与 `v-memo`。

### 4.4 取舍

- 导入变慢、占盘变大，换阅读流畅：典型 1.8 MB 书多 0.37 s / 8 MB；21.8 MB 的压力样本多 6.6 s / 144 MB（这部分空间在分析开始时本来也会写入）。
- 失败降级：登记失败只是回到「旧修订 + 每章重解析」，不影响导入与阅读。
- 旧书（P2 之前导入且未分析）仍走 legacy；由 P5-03 的迁移统一解决，本轮不动其数据。

## 5. 契约变更

- `PlaybackStateEvent` 增加可选字段 `activeClientId: str | None`（仅加字段，版本仍为 1）。
- 重新生成：`docs/contracts/schema/contract.v1.json`、`web/src/api/contract.gen.ts`；digest `ce1e67b691f5d46a` → `bd288d5a5b9b8019`，`gen_web_contract.py --check` 一致。
- 前后端必须同版本发布（计划 §9 的既有要求）；P4-08 验收报告里的旧 digest 属于当时记录，不回填。

## 6. 验证

```powershell
..venvScriptspython.exe -m pytest -q                       # 608 passed, 217.6s
cd web; .\node_modules\.bin\vitest.cmd run                  # 23 files / 145 tests passed
cd web; .\node_modules\.bin\vue-tsc.cmd -b                  # exit 0
cd web; .\node_modules\.bin\vite.cmd build                  # dist entry JS 234.53 kB / gzip 85.77 kB
..venvScriptspython.exe scriptsgen_web_contract.py --check # version=1 digest=bd288d5a5b9b8019
```

真实 Chromium（隔离数据目录 + 假 TTS）：

1. HTTP 导入 `web/e2e/fixtures/sample_book.txt` → DTO 直接返回 `revisionKind=canonical`；
2. 阅读页渲染正常（正文、段落分段、规范修订徽标、控制条「第 1 句 / 4 句」）；
3. 打开第二个标签页 → 显示「另一标签页正在控制播放 / 接管播放」（改前不可能出现）；
4. 第二标签页点「接管播放」→ **第一标签页不刷新即转为观察态**（M3 广播生效）；
5. 第二标签页播放 → 推进到「第 4 句 / 4 句」，console 无 error。

## 7. 未执行 / 边界

| 项 | 原因 | 后续 |
|---|---|---|
| 真实 Edge TTS / MiMo / 云端 LLM | 无凭据/无外网 | 阻塞最终 Qt 退役（G5-pre），与 P4-08 一致 |
| Playwright E2E | 本机内核下载仍不可用（P4-08 已记录） | 网络可用时 `npm run test:e2e` |
| 两个**独立浏览器配置**的标签页对比 | 本次只做了同浏览器双标签页（sessionStorage 已按标签页隔离） | 可留 G5-pre 回归 |
| 旧书（legacy 库）读取性能 | 未迁移、未重解析 | P5-03 迁移后消失；如需临时缓解可另行评估 |
| `revision_segments.text` 存储冗余 | 属 P2 存储设计 | P5/P6 决定是否重建 |

## 8. 结论口径

- P4-01—P4-08 的功能矩阵与 P4-08 验收结论不变；本轮修的是**验收没覆盖到的执行路径**（分析前的阅读、双标签页、接管广播）与对应的性能。
- 读侧性能已可量化：典型书单章 4.3—4.5 ms（热），压力样本 13.8 ms（热），均远低于计划 §13 的「热章节视图 P95 ≤ 500 ms」。
- 未提交：本轮改动在工作树中，等确认后再一并提交。
