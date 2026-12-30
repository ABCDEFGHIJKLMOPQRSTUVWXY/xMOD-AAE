# xMOD-AAE 语音合成编辑器（Studio）完整解决方案

> 状态：设计定稿，待实施。
> 日期：2026-12-28。
> 前置调研：`docs/research/TTS_STUDIO_EVALUATION.md`。
> 已确认的决策（用户 2026-12-28）：**默认引擎纯云端 MiMo；编辑器先做独立项目；音调做到句级半音偏移；PoC 与 P6-03 真实模型对照合并做。**

## 1. 目标、范围与非目标

**目标**：在 xMOD-AAE 内新增独立的「配音工作台（Studio）」，用户粘贴一段剧情文本，即可：
自动/人工切句并分配角色 → 为每句设置角色与音色、情绪（标签+强度+可选自然语言）、句级音高偏移（半音）、语速、音量、停顿 → 逐句试听/重新生成/生成历史/锁定 → 整段拼接导出 MP3/WAV 与时间轴 JSON。

**M1–M2 范围**：
- 独立项目（`source_type=script`），不依赖书籍分析；可从文本粘贴创建，可选导入书章节在 M3。
- 句级参数：角色/音色、情绪、半音偏移、语速、音量、句前/句后停顿、行内标签（引擎标签）。
- 单句合成、试听、重生成、生成历史、锁定、行状态（pending/ok/stale/failed）。
- 整段批量合成（后台线程 + 轮询）、拼接、导出 MP3/WAV + 时间轴 JSON。
- 角色音色：预置音色、文本设计（voicedesign）、克隆样本（voiceclone）。
- LLM 自动分角色与情绪预标注（M2；M1 先规则基线 + 人工）。
- 新页面 `#/studio` 与新契约；不动现有阅读器/播放链路。

**明确不做**（M1–M2）：
- 句内/逐字音高曲线、钢琴卷帘、音符编辑、颤音/气声/张力/共振峰曲线；
- 歌声合成、多轨混音/伴奏/背景音乐、视频与字幕烧录；
- 本地模型/离线合成（用户已选纯云端 MiMo）；
- 实时流式试听（逐句非流式合成；朗读器的流式链路不动）；
- 多人协作、公网部署、外发分享；
- 改造现有阅读器的缓存/播放语义。

**完成定义**：第 11 节验收全过 + 第 12 节 P0 真实链路 PoC 有结论并回写。

## 2. 总体架构

```
web/src/views/StudioPage.vue（+ components/studio/*, stores/studio.ts）
        │  REST  /api/studio/*   （X-Contract-Version: 1）
        ▼
src/server/endpoints/studio.py（FastAPI 路由，鉴权 require_token）
        ▼
src/services/studio_service.py（项目/角色/行/任务编排；校验与事务）
   ├── src/studio/store.py        SQLite（schema 13 的 5 张表）
   ├── src/studio/splitter.py     确定性切句 + 对白/旁白（复用 text_processor.dialogue）
   ├── src/studio/labeler.py      LLM 角色/情绪标注（复用 make_llm_caller；M2）
   ├── src/studio/tts_client.py   MiMo Studio 请求构造与调用（非流式 WAV）
   ├── src/studio/renderer.py     单句渲染：参数→缓存→后处理→takes；批量渲染
   ├── src/studio/exporter.py     拼接、响度/音量、编码 MP3/WAV、时间轴 JSON
   └── src/studio/pitch_shift.py  ffmpeg rubberband 半音偏移（子进程）
        ▼
src/tts_engine/cache_manager.py   复用 CacheManager（键 = v|driver|voice|params|text）
src/tts_engine/audio_converter.py 复用 ffmpeg 封装（wav→mp3）
src/character_engine/voice_design.py  复用音色描述模板（角色声线描述）
```

设计原则：
1. **Studio 独立于阅读器链路**：不把句级情绪/音高参数塞进现有 `TTSDriver` 的播放语义，避免影响已冻结的缓存/预载/播放契约；MiMo 调用在 `src/studio/tts_client.py` 独立实现（共享凭据读取与 HTTP 辅助）。
2. **参数即缓存键**：影响输出的语义参数全部进入缓存指纹（见 §4），改参数即重合成，不改参数命中缓存。
3. **后期与引擎分离**：音高偏移（半音）、音量增益、停顿由本地确定性地实现；情绪、语速、音色、行内标签交给 MiMo 指令/标签层。
4. **人工优先**：锁定行、人工改派永不被自动标注/重新切句覆盖。
5. **失败显式**：任何后处理/合成失败都记录行错误并置 `failed`，绝不静默产出未处理音频。

## 3. 数据模型（SQLite schema 13）

M1 新增 5 张表；迁移 `_migrate_v12`（沿用 `_V*_TABLES` 常量与 `PRAGMA user_version = 12` 机制，放在 `src/storage/migrations.py`）。不改动任何既有表。M2 通过 `_migrate_v13` 仅增两列：`studio_roles.source TEXT NOT NULL DEFAULT 'user'`（`user`/`llm`）与 `studio_lines.role_source TEXT NOT NULL DEFAULT ''`（`''`/`rule`/`manual`/`llm`），并对既有行回填（已有 `role_id` 的行 `role_source='rule'`，角色 `source='user'`）；仍不改既有书籍/分析表。

```sql
CREATE TABLE IF NOT EXISTS studio_projects (
  id TEXT PRIMARY KEY,                       -- uuid4 hex
  title TEXT NOT NULL DEFAULT '',
  source_type TEXT NOT NULL DEFAULT 'script',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  settings_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS studio_roles (
  id TEXT PRIMARY KEY,                       -- uuid4 hex
  project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  alias TEXT NOT NULL DEFAULT '',             -- 逗号分隔的别名，用于规则匹配
  color TEXT NOT NULL DEFAULT '',             -- 前端色标
  voice_mode TEXT NOT NULL DEFAULT 'preset',  -- preset | voicedesign | voiceclone
  driver_id TEXT NOT NULL DEFAULT 'mimo',
  voice_id TEXT NOT NULL DEFAULT '',          -- preset: 音色名；clone: 样本 id
  voice_description TEXT NOT NULL DEFAULT '', -- voicedesign 描述
  sample_path TEXT NOT NULL DEFAULT '',       -- voiceclone 参考样本（相对 data_dir）
  sample_hash TEXT NOT NULL DEFAULT '',       -- 样本 sha256（进缓存键）
  locked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_lines (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL DEFAULT 0,            -- 项目内顺序（保存时重排）
  kind TEXT NOT NULL DEFAULT 'narration',     -- narration | dialogue
  text TEXT NOT NULL DEFAULT '',
  role_id TEXT REFERENCES studio_roles(id) ON DELETE SET NULL,
  params_json TEXT NOT NULL DEFAULT '{}',     -- 归一化后的句级参数（§4）
  locked INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',     -- pending|ok|stale|failed
  audio_key TEXT NOT NULL DEFAULT '',         -- 当前选定 take 的 key
  duration_ms INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_takes (
  id TEXT PRIMARY KEY,
  line_id TEXT NOT NULL REFERENCES studio_lines(id) ON DELETE CASCADE,
  cache_key TEXT NOT NULL,                    -- 最终音频指纹（含后处理参数）
  audio_path TEXT NOT NULL,                   -- 相对 cache/studio 的文件名
  params_json TEXT NOT NULL DEFAULT '{}',     -- 该次合成的参数快照
  selected INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS studio_exports (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
  format TEXT NOT NULL,                       -- mp3 | wav
  path TEXT NOT NULL,
  timeline_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_studio_lines_project ON studio_lines(project_id, idx);
CREATE INDEX IF NOT EXISTS idx_studio_takes_line ON studio_takes(line_id, created_at);
CREATE INDEX IF NOT EXISTS idx_studio_roles_project ON studio_roles(project_id);
```

说明：
- 行文本按**纯文本**存储，不含标签；`(风格)` 与 `[音频标签]` 由渲染器按参数拼接，原文可回显、可审计。
- **旁白角色**：创建项目时自动建一个项目级角色 `旁白`（`name="旁白"`、`voice_mode=preset`、默认 `语音=Mimo 默认/冰糖`，可在角色面板改）；`settings_json.narratorRoleId` 指向它，旁白片段默认绑定；该角色不可删除（可改名/改音色）。
- `studio_takes` 保留每次生成（ElevenLabs Studio 的生成历史）；`studio_lines.audio_key` 指向当前选中 take。
- 删除项目：删 lines/roles/takes/exports 行 + 删除 `studio/voices/<projectId>/` 样本与 `cache/studio/<projectId>/` 派生音频 + 导出文件（由 service 逐一校验路径在数据目录内后删除，需 `?purge=true` 才删文件，默认只删库记录并保留文件可在界面确认？——**定案**：删除项目级联删数据库记录与 `studio/` 下样本/导出；`cache/studio/` 属于可再生派生数据，留待缓存清理）。

## 4. 参数模型与归一化

### 4.1 句级参数（`params_json` 的 pydantic 模型 `StudioLineParams`）

| 字段 | 类型/值域（服务端校验） | 默认 | 语义 | 实现方 |
|---|---|---|---|---|
| `emotion.tags` | `list[str]`，≤3 个，每个 ≤16 字 | `[]` | 情绪/风格标签（如 `["悲伤"]`） | MiMo `(标签)` 前缀 + 指令 |
| `emotion.intensity` | `float` 0.0–2.0 | `1.0` | 强度：0.5 轻/1.0 正常/1.8 强 | 指令措辞（见 §5.4） |
| `emotion.text` | `str` ≤120 字 | `""` | 自由表演指导（导演式，追加到指令） | MiMo `user` 指令 |
| `pitch_st` | `float` -12.0–12.0，UI 限制 ±2（2026-12-30 听测后缩窄），步长 0.25 | `0.0` | 整句半音偏移（保时长） | **本地后处理**（rubberband） |
| `rate` | `float` 0.5–2.0 | `1.0` | 语速倍率（>1 更快） | `rate_mode=atempo`：**本地后处理**；`instruction`：MiMo 指令（见 §20） |
| `rate_mode`（API `rateMode`） | `"atempo"` \| `"instruction"` | `"atempo"` | 语速实现：本地 atempo（时长精确）/ MiMo 指令（听感更自然、时长有偏差）；voicedesign 无法发指令→实际按 atempo | params + renderer |
| `volume_db` | `float` -12.0–+6.0 | `0.0` | 句级增益 | **本地后处理**（ffmpeg volume） |
| `pause_before_ms` | `int` 0–3000 | `0` | 句前静音 | **本地拼接** |
| `pause_after_ms` | `int` 0–3000 | `0` | 句后静音 | **本地拼接** |
| `inline_tags` | `[{ "at": int, "tag": str }]`，`at` 为原文字符偏移（0..len(text)），`tag` ≤24 字 | `[]` | 行内 `[音频标签]`/`(指导)` | MiMo `assistant` 文本拼接 |

不进入参数/不影响输出的字段：`locked`、角色名、颜色等。

### 4.2 归一化与缓存指纹（关键）

- 归一化：省略默认值；`pitch_st` 四舍五入到 0.25；`rate` 到 0.01；`volume_db` 到 0.1；`tags` 去重保序；`inline_tags` 按 `at` 排序。
- **指纹参数** `cache_params`（进 `CacheManager.get_cache_key` 的 `voice_params` 位置）只含语义字段：
```json
{
  "studioRev": 1,
  "postRev": 1,                  // 后处理算法/参数版本（rubberband/atempo）
  "model": "mimo-v2.5-tts-voiceclone",
  "user": "",                    // 最终 user 内容：执行指令（instruction 模式含语速）或 voicedesign 描述
  "assistant": "(悲伤)你好（叹气）。",
  "pitchSt": 0.0,
  "rate": 1.0,                   // 对所有模式入指纹（2026-12-30 起）
  "rateMode": "atempo",          // 仅 rate != 1.0 时写入实际生效模式；voicedesign 恒 atempo
  "volumeDb": 0.0,
  "sampleHash": "…"              // 仅 voiceclone
}
```
> 2026-12-30 落地（§16/§19/§20）：语速改为双模式后（`rateMode`）——`atempo` 模式 `user` 不含语速、由本地后处理执行；`instruction` 模式语速写入 `user` 指令、不跑 atempo；`rate != 1.0` 时 `rateMode`（取实际生效值，voicedesign 恒 `atempo`）入指纹，rate=1 时两模式输出相同不入指纹。voicedesign 下 `user` 固定为音色描述，强度/指导不发送、不做后处理 → 不入指纹；情绪标签仍进入 `assistant` 前缀 → 照常影响指纹。
- 路径、base64、绝对路径**不进**指纹（`sample_path` 用 `sample_hash` 代替）。
- 缓存文件：原始 TTS 响应不单独作为行缓存；一次渲染 = 一次 MiMo 调用（命中则不调）+ 本地后处理，结果按 `cache_params` 的键落盘（复用 `CacheManager` 的原子发布/旧键兼容机制，独立命名空间目录 `cache/studio`）。
- 现有 `CacheManager.get_cache_key(text, voice, speed, driver_id, voice_params)` 的 `speed` 不参与键；Studio 的 `rate` 必须放进 `cache_params`（不能复用播放 speed）。
- **切句/文本变化**：`text` 本身是键的一部分；改文本自动失效。
- **参数变化**：行参数变更 → `status=stale`（若已有音频）→ 渲染后生成新 take 并选中，旧 take 保留。

### 4.3 状态机

```
pending ──render()──► ok ──参数/角色/文本变更──► stale ──render()──► ok
   │                   │
   └──失败──► failed ◄─┘（error 记录）
```
- `locked=1` 的行：不允许自动标注重写、切句重排移动、批量渲染覆盖；人工解除锁定后可改。
- 渲染失败保留 `error`（截断到 500 字符），不覆盖原 `audio_key`（若已有选定 take，继续可用）。

## 5. MiMo 云端接入

### 5.1 三种模型与请求形态（依据 MiMo 官方文档）

通用：`POST https://api.xiaomimimo.com/v1/chat/completions`；同步非流式；返回 `choices[0].message.audio.data` 的 base64 WAV（PCM16，24 kHz mono；以实际解码校验为准）。目标文本必须在 `role=assistant` 的 `content`；`role=user` 为可选自然语言指令（voicedesign 必填=音色描述）。

| voice_mode | model | user | assistant | audio |
|---|---|---|---|---|
| `preset` | `mimo-v2.5-tts` | 风格指令（可为空） | `(标签)文本` + 行内标签 | `{"format":"wav","voice":"冰糖"}` |
| `voicedesign` | `mimo-v2.5-tts-voicedesign` | 音色描述（必填；**不追加句级指令**，避免音色漂移） | `(标签)文本` + 行内标签 | `{"format":"wav","optimize_text_preview":false}` |
| `voiceclone` | `mimo-v2.5-tts-voiceclone` | 风格指令（可为空） | `(标签)文本` + 行内标签 | `{"format":"wav","voice":"data:audio/wav;base64,<sample>"}` |

约束与校验（客户端侧先做，失败即报，不浪费请求）：
- 样本：mp3/wav；base64 后 ≤ 10 MB；每次请求读文件按 `sample_hash` 缓存于进程内（LRU 小容量）避免重复编码。
- 文本：单句 ≤ 500 字符（切句器保证 ≤ 200，超长参数检查）；`optimize_text_preview` 永远 false（不润色用户文本）。
- `(风格)` 前缀只在 `emotion.tags` 非空时生成；格式 `(标签1 标签2)`，标签内不允许括号/换行（归一化时过滤）。
- 行内标签：把 `inline_tags` 按 `at` 升序插进原文（原文不含任何标签）；标签文本由用户输入，服务端拒绝含换行的标签。
- 认证：复用设置 `mimo_api_key`（`settings_service`/`secret_store`，不落日志）；请求头 `Authorization: Bearer`（与现有 `mimo_driver.py` 一致，已验证可用）。
- 重试：仅对超时/连接错误/HTTP 429/5xx 重试 3 次（1s、2s、4s 退避）；4xx（除 429）立即失败；超时 90 s/句（单句短文本）。

### 5.2 角色音色策略（待 PoC ① 校准）

角色音色三种模式，用户在角色面板选择：

1. **preset 预置**：直接选 MiMo 预置音色（冰糖/茉莉/苏打/白桦/Chloe/Mia/Milo/Dean）。零成本、稳定；角色多时会复用音色。
2. **voicedesign 文本设计**：填写音色描述（自动从角色名/性别/年龄/性格/说话风格模板生成，复用 `character_engine/voice_design.py`，可手改）；每句请求都用该描述。**风险**：每次按描述重新生成音色，跨句可能漂移 → PoC ① 验证。
3. **voiceclone 克隆样本（推荐默认流程）**：
   - 角色创建/生成样本：用 `voicedesign` + 音色描述 + 固定试听文本（「这是一段用于固定音色的试音文本。」或用户输入）生成 3 个候选 WAV（POST `roles/{id}/design-samples`），用户试听后选定；
   - 选定样本规范化（ffmpeg：去首尾静音、单声道/保持采样率、转 WAV、响度归一）→ 存 `studio/voices/<projectId>/<roleId>.wav`，记 `sample_hash`；
   - 之后全部句子用 `voiceclone` + 该样本 + 句级指令/标签；角色 `voice_mode=voiceclone`、`voice_id=<roleId>`；
   - 用户也可上传自己的 mp3/wav 样本直接克隆（校验格式/时长 5–30 s/大小）。
   - 样本仅供 MiMo 服务调用使用，只存本地；报告/日志不出现样本内容。

**默认**：新角色可选预置（M1 立即可用）或「用描述设计样本」（M2 完整流程；M1 可先用 voicedesign 逐句，PoC 后决定是否必须固化样本）。PoC 结论回写本节。

**P0 结论（2026-12-30，`docs/reports/studio/P0_MIMO_POC.md` §2/§9）**：同描述 voicedesign 5 次 F0 中位 225.7–294.8 Hz（CV 9.1%）→ 逐句 voicedesign 会漂移，不能作为长期音色；用其样本的 voiceclone 5 次 F0 CV 3.3% 更稳，但延迟中位 4.7s、长尾 24–36s。**听测确认**：同一性 voiceclone **5/5** vs voicedesign **2/5**（用户备注「voicedesign 的 5 组听起来都不一样」）→ **确认「voicedesign 选样 → voiceclone」默认流程**；M1 现状（preset / voicedesign）保持到 M2 样本流程上线。

### 5.3 句级半音偏移（`pitch_st`）

- 纯云端 MiMo **没有**数值 pitch 参数 → 用本地后处理实现，保证精确与可验证。
- 实现：`src/studio/pitch_shift.py`，调用 ffmpeg（沿用设置 `ffmpeg_path`，空则 PATH）：
```
ffmpeg -hide_banner -y -i in.wav -af "rubberband=pitch=<ratio>:tempo=1:formant=preserved:pitchq=quality" -c:a pcm_s16le out.wav
ratio = 2 ** (pitch_st / 12)
```
  已确认本机 ffmpeg 8.0.1-full 含 `rubberband` 滤镜，选项含 `pitch/tempo/formant/pitchq`。`formant` 默认 `shifted`，方案取 `preserved` 以保持角色音色（**P0 ⑤ 听测：preserved/shifted 均评 `both_bad`、无偏好 → 保持 `preserved` 默认**）。
- 边界：**UI 限 ±2**（2026-12-30 用户听测后确认并改码，§20；步长 0.25；检查器提示「±4 起不可接受」）；服务端仍允许 ±12。**P0 ⑤ 听测**：±2 自然度仅 2–3/5、±4 为 1–2/5 且判「不可接受」→ 自然度目标 ≥4/5 未达标，保持 `preserved` 默认并缩窄 UI。`pitch_st == 0` 完全跳过后处理（`pitch_st` 仍入指纹，音频与不处理相同）。
- 顺序：MiMo WAV → 音量增益（`volume=<dB>dB`）→ 音高偏移（rubberband）→ 语速（`atempo=<rate>`，§19）→ 统一采样率 24 kHz mono 16-bit 写缓存。默认（0/0/1.0）跳过。
- 失败策略：ffmpeg 非零退出/输出为空 → 该句渲染失败（`failed`，error 记录 stderr 末尾 800 字符），不产出未移调音频。
- 验证（PoC ⑤ / 单测）：时长变化 ≤ 20 ms；F0 中位数比 ≈ `2^(st/12)`（±1.5%）→ 客观达标（误差 0.33%–1.34%）；**听测自然度 ≥4/5 未达标**（±2 2–3 分、±4 1–2 分，见 §18.4）。
- 注意：半音偏移是**整句**统一移调，不是句内曲线（用户已确认）。

### 5.4 情绪/语速/标签 → MiMo 文本的映射

最终 `style_instruction`（仅在 preset/voiceclone 模式发送给 MiMo 的 `user`；voicedesign 模式的 `user` 只放音色描述）：

```
{emotion.text ? emotion.text + "。" : ""}
用{情绪标签表达}的语气说话，情绪强度{轻/正常/强烈}，语速比平时{快/慢}{N}%，音调与重音按情绪自然变化。
```
- 情绪标签表达：直接列出 `emotion.tags`（如「悲伤、压低」）；无标签时写「自然」。
- 强度措辞：<0.75「轻微克制」/ 0.75–1.3「正常」/ >1.3「强烈夸张」；自由文本 `emotion.text` 原样优先（用户自定义覆盖模板后半句）。
- `rate`：**双模式（`rateMode`，默认 `atempo`；2026-12-30 改码，见 §19/§20）**：
  - `atempo`（默认）：不写入指令，`rate != 1.0` 时本地 `atempo=rate`（时长精确；P0 听测自然度 3–4/5）；
  - `instruction`：`rate != 1.0` 时写回指令 `语速比平时快/慢 N%`（`N = round(|rate-1|*100)`），不跑 atempo（听感更自然 4–5/5，但时长偏差大：0.8 实测均值 1.642× 目标 1.25×，且个别样本吞字/读错）；
  - voicedesign 的 `user` 固定为音色描述、无法发送指令 → 一律按 `atempo` 生效（指纹同 atempo）。
  - P0 听测后用户选择双模式，兼顾「默认时长精确」与「需要自然度时可选指令」。
- `style_tags`：`emotion.tags` 原样 → `(标签1 标签2)` 前缀；空则不加。
- 行内标签：`inline_tags` 按 `at` 插入 `assistant` 文本；有效标签建议以官方示例为准（UI 提供快捷按钮：`（叹气）`、`（轻笑）`、`（苦笑）`、`（语速加快）`、`（沉默片刻）`、`（小声）`、`（提高音量）`、`（哽咽）` 等；用户也可输入自定义，服务端只做长度/换行校验）。
- 语速/音量/停顿/半音均**不**改动用户正文；全部由指令/后处理实现，正文原样可追溯。
- **P0 听测（2026-12-30，§18.4）**：5 情绪可分辨仅 1/5（用户：基本都像平静；稳定性 3–4、轻微音色漂移）→ 现有「标签 + 指令」情绪控制力弱、不达标；行内标签文字泄漏 0/15（达标），但可听效果均值 2.0（叹气1/轻笑3/苦笑2/语速加快3/沉默片刻1）→ 仅弱提示。M2 需重做情绪提示/词表并复测；UI 不宣称强情绪控制。

### 5.5 调用失败与限流

- 单句同步渲染带 3 次重试；结果写 take/缓存（命中不调用）。
- 批量渲染默认并发 2（设置 `studio_concurrency` 可选 1–4；M1 实装单线程串行，见 §16），遇到 429 退避并降并发；批量任务状态给前端轮询（`GET /api/studio/jobs/{id}`）。P0 ⑥ 实测 30 句串行 0 失败/0 次 429，延迟 p50 2.25s / p95 4.88s（最长 5.87s）。
- 每句调用前检查：项目存在、行存在、角色存在/音色完整（preset 需 voice_id；voicedesign 需描述；voiceclone 需 sample 文件且 hash 校验通过）；不满足返回 400 错误信息，不发请求。
- 费用提示：新建项目/首次批量渲染时 UI 展示「将调用 MiMo 云端合成 N 句」（不估算金额，只提示会消耗额度）。

## 6. 文本处理：切句、角色分配与 LLM 标注

### 6.1 确定性切句（`splitter.py`）

输入：原始文本（≤ 200,000 字符/项目，超出拒绝）。
步骤（纯函数、可单测）：
1. 规范化换行（`\r\n`→`\n`），按空行/换行分段落，保留段落序号；
2. 对每段调 `text_processor.dialogue.extract_spans(text, min_quote_len=1, min_span_len=1)` → 对白片段（`is_dialogue=True`）/旁白片段；
3. 每个片段内按句末标点切句：`。！？!?…；;` 以及换行；省略号/连续标点归并到同一句；引号内的句末标点不切断（配对引号处理）；
4. 超长句（> 200 字）按逗号/顿号切到 ≤ 200 字，仍超长则硬切；每句记录原文的 `(para_index, start, end)`（编辑器定位与未来回写用，不落库也可重算）；
5. 产出 `StudioLineDraft { kind, text, para, start, end }`。

**重新切句（对已有项目的 split 再次调用）**：
- 已锁定行保留（按 `text` 精确匹配原行）；
- 未锁定行：文本集合与旧行匹配的复用旧 id/角色/参数（按文本+顺序匹配）；不匹配的新建；删除的旧行（若无锁定/take）移除。
- 状态：参数或文本变了的行 → `stale`；新增 → `pending`。

### 6.2 角色分配

- **规则基线（M1）**：
  - 项目自动创建 `旁白` 角色（可改音色）；旁白片段 → `旁白`；
  - 对白片段 → 若上一句旁白/前文出现已注册角色名或别名（精确子串匹配）则绑到最近出现者；否则 `role_id=NULL`（未分配，UI 高亮提示，用旁白音色渲染但不写入角色）。
  - 用户可新建角色（名字+别名+音色/设计描述）；改名/删除角色时：行 `role_id` 置空（设置 `ON DELETE SET NULL`）并标 `stale`。
- **LLM 标注（M2）**：`labeler.py` 用现有 `analysis_pipeline.analyzer.make_llm_caller(settings)`（复用 `llm_mode/llm_endpoint/llm_api_key/llm_model` 路由，支持 cloud/ollama），一次请求≤ 40 句 + 项目角色表（名字/别名/描述）+ 上下文（前后 2 句）；要求返回严格 JSON：`[{"id": "<line_id>", "role": "<角色名或新角色名>", "emotion": "<1-3 个标签>", "confidence": 0.x}]`；校验：未知行 id 丢弃、未知角色名可新建角色（标记 `source=llm`，用户可合并/忽略）、情绪标签映射到已知标签表（映射不到保留原词但长度裁剪）。
  - 保护：`locked=1` 行不覆盖；已有 `role_id` 人工设置的记录 `role_source=manual`（或行级 `locked`），LLM 结果不覆盖。
  - 失败/解析失败：不写任何结果，返回错误并保留现状；可重试。
  - 触发：M2 页面按钮「AI 分角色标情绪」（手动触发，不自动烧钱）。
  - 权限：调用的是用户已配置的 LLM（与项目既有分析同一套设置）；提示费用。

### 6.3 情绪标签词表

`EMOTION_TAGS` 表（前后端共用，放 `contracts` 或独立 JSON）：采用 MiMo 文档推荐风格词，分为：
- 基础：开心、悲伤、愤怒、恐惧、惊讶、兴奋、委屈、平静、冷漠
- 复合：怅然、欣慰、无奈、愧疚、释然、嫉妒、厌倦、忐忑、动情
- 语调：温柔、高冷、活泼、严肃、慵懒、俏皮、深沉、干练、凌厉
- 其他（用户自定义文本，不校验词表）。
UI 多选最多 3 个；显示中文标签，存储原词。

## 7. 渲染、缓存与导出

### 7.1 单句渲染（`renderer.render_line(line_id, force=False)`）

1. 读行/角色/项目；组装 `params` → 归一化 → `cache_params`（§4.2）；
2. `cache_key = CacheManager.get_cache_key(text, voice_id, driver="mimo", speed=1.0, voice_params=cache_params)`；目录 `cache/studio/<project_id>/`；
3. 命中：直接读音频 → 更新 take/行（若 `force` 或参数变化则重新建 take 或选已有 take；不重复调 API）；
4. 未命中：`tts_client.synthesize_mimo(...)` → WAV bytes → 写临时文件 → 后处理（音量/半音；`rateMode=atempo` 时的语速 atempo；`instruction` 的语速已进指令，不再处理音频）→ 校验（可解码、时长>0）→ 原子落盘为 `<cache_key>.wav`；
5. 写 `studio_takes`（若同 `cache_key` 已有 take 则复用该 take 并设为 selected）；更新行 `status=ok, audio_key, duration_ms, error=''`；
6. 异常：`status=failed, error=...`；保留旧 `audio_key`；API 返回 4xx/5xx 由路由映射（校验类 400/404/409，外部调用失败 502）。
- `force=True`：跳过缓存直接调用（PoC/重新掷骰子用）；新 take 插入并 selected。
- 并发同 key：`CacheManager` 已有 key 锁机制；**定案**：Studio 用独立实例 `CacheManager(cache_dir=<data>/cache/studio, file_ext="wav")`（构造签名已支持 `file_ext`），独立配额与清理语义，避免污染阅读器 500MB 缓存；渲染器与批量线程共享该实例。

### 7.2 批量渲染

- `POST /api/studio/projects/{id}/render` `{lineIds?: [...], staleOnly?: true, force?: false}` → 创建内存任务（uuid，单进程后台线程 + `ThreadPoolExecutor(max_workers=2)`）；遍历目标行（跳过 locked 且已 ok 的行），逐行调 `render_line`；任务状态（total/done/failed/currentLineId/errors 摘要）存内存 + `GET /api/studio/jobs/{id}` 查询；进程重启后任务丢失（行状态 `pending/stale` 天然可重跑）。
- 内存任务表最多保留 20 条（FIFO 淘汰）；M1 不做取消（M2 加 `DELETE /api/studio/jobs/{id}` 设取消标志）。
- 批量渲染不改写锁定行（除非用户显式解除锁定）。

### 7.3 导出（`exporter.py`）

- 前置：目标行全部有选中 take 且 `status=ok`（`stale/pending/failed` 时：`autoRender=true`（默认）先同步渲染缺失行，或者返回 409 + 问题行列表；设计：API `{format, autoRender=true|false}`，默认 true，失败时返回 409 与清单）。
- 拼接（标准库 `wave`，统一 24 kHz mono PCM16）：
  - 句前 `pause_before_ms`、句后 `pause_after_ms` 写入静音；
  - 若不满足标准格式（采样率/声道不同），先 ffmpeg 转 24k mono s16le（`-ar 24000 -ac 1`）再拼；
  - 拼接顺序按 `idx`。
- 可选整段响度：M1 不做（避免响度算法依赖与副作用）；`volume_db` 逐句已生效。
- 编码：WAV 直接写；MP3 用 `audio_converter.wav_to_mp3`（复用现有 ffmpeg `-f mp3 -q:a 2`）→ 文件落在 `{data_dir}/studio/exports/<project_id>/<export_id>.<ext>`。
- 时间轴 JSON：`{projectId, format, durationMs, lines:[{lineId, idx, roleId, roleName, kind, text, startMs, endMs, audioKey, cacheHit}]}`；同时写 `studio_exports` 行。
- 下载：`GET /api/studio/exports/{exportId}/download` 返回 `FileResponse`（`require_token`；与现有 `/api/audio/...` 鉴权方式一致）；文件名用 `Content-Disposition`（UTF-8 处理）。
- 导出为同步请求（长项目可能耗时；M1 先同步 + 前端 loading；M2 可改任务）；单次导出成功后返回 `{exportId, downloadUrl, timeline}`。

## 8. API 设计（新增 `/api/studio`）

通用约定：全部 `Depends(require_token)`；响应/请求用 pydantic 模型注册进契约；错误用现有 `make_api_error` 信封与错误码（`not_found` / `validation_error` / `conflict` / `upstream_error` / `busy`）；请求头 `X-Contract-Version: 1` 沿用全局守卫。

| 方法 & 路径 | 请求要点 | 响应要点 |
|---|---|---|
| `POST /api/studio/projects` | `{title, text}`（M1 仅 script） | `StudioProjectDetail`（自动切句 + 默认旁白角色 + lines）；文本超限 400 |
| `GET /api/studio/projects` | — | `StudioProjectList`（id/title/updatedAt/lineCount/statusSummary） |
| `GET /api/studio/projects/{pid}` | — | `StudioProjectDetail`（roles + lines（含 params、status、durationMs、selectedTake）+ jobs 摘要） |
| `PATCH /api/studio/projects/{pid}` | `{title?}` | `StudioProjectDetail` |
| `DELETE /api/studio/projects/{pid}` | — | `OkResponse`；级联删库 + 样本/导出文件 |
| `POST /api/studio/projects/{pid}/split` | `{text}` | `StudioProjectDetail`（按 §6.1 重切；保留锁定行） |
| `POST /api/studio/projects/{pid}/label` | `{lineIds?}` | `{updated, createdRoles[], failed[]}`（M2；LLM 标注） |
| `POST /api/studio/projects/{pid}/roles` | `{name, alias?, color?, voiceMode, voiceId?, voiceDescription?}` | `StudioRole` |
| `PATCH /api/studio/roles/{rid}` | 同创建字段（可选）+ `samplePath?` | `StudioRole`；若影响行参数则受影响行 `stale` |
| `DELETE /api/studio/roles/{rid}` | — | `OkResponse`；`studio_lines.role_id` 置空并 `stale` |
| `POST /api/studio/roles/{rid}/design-samples` | `{count?=3, text?}` | `{samples:[{sampleId, audioUrl, durationMs}], roleId}`（M2；voicedesign 候选，临时存 `studio/voices/_candidates/`） |
| `POST /api/studio/roles/{rid}/select-sample` | `{sampleId}` | `StudioRole`（固化样本为 `sample_path`/`sample_hash`，`voice_mode=voiceclone`） |
| `PATCH /api/studio/lines/{lid}` | `{text?, roleId?, params?, locked?}` | `StudioLine`（文本/角色/参数变更 → 若已有音频置 `stale`；校验参数） |
| `POST /api/studio/lines/{lid}/render` | `{force?: false}` | `StudioLine`（含新 take / 当前 audioUrl） |
| `GET /api/studio/lines/{lid}/takes` | — | `{takes:[{takeId, createdAt, params, audioUrl, selected}]}` |
| `POST /api/studio/lines/{lid}/takes/{tid}/select` | — | `StudioLine` |
| `DELETE /api/studio/lines/{lid}/takes/{tid}` | — | `OkResponse`（不可删当前选中 take 的最后一条？允许删后选中变空并 stale） |
| `GET /api/studio/lines/{lid}/audio` | — | `FileResponse` wav（当前选中 take；无则 404） |
| `GET /api/studio/samples/{sid}/audio` | — | 候选样本音频（临时） |
| `POST /api/studio/projects/{pid}/render` | `{lineIds?, staleOnly?, force?}` | `{jobId}`（202） |
| `GET /api/studio/jobs/{jobId}` | — | `{jobId, status(queued/running/done/part/failed), total, done, failed, errors:[...]}` |
| `POST /api/studio/projects/{pid}/export` | `{format:"mp3"|"wav", autoRender?:true}` | `StudioExport`（含 `exportId, downloadUrl, durationMs, timeline`） |
| `GET /api/studio/exports/{eid}/download` | — | `FileResponse`（mp3/wav） |
| `GET /api/studio/emotion-tags` | — | 标签词表（可静态常量，前端本地也可） |

新增 DTO（`src/server/contracts/models_studio.py`）：
`StudioProjectSummary, StudioProjectList, StudioProjectDetail, StudioRole, StudioRoleCreateBody, StudioRolePatchBody, StudioLine, StudioLineParams, StudioEmotion, StudioInlineTag, StudioTake, StudioLinePatchBody, StudioRenderBody, StudioJob, StudioJobStatus, StudioExport, StudioExportBody, StudioLabelBody, StudioLabelResult, StudioSample, StudioSamplesResponse, StudioSelectSampleBody`。

契约影响与流程：
1. 新模型加入 `contracts/document.py` 的 GROUPS 与 `contracts/__init__.py` 导出；
2. 新端点模块加入 `contracts/registry.py::_endpoint_modules` 并在 `server/app.py` include（与现有端点同顺序末尾）；
3. 运行 `python scripts/gen_web_contract.py` 重新生成 `docs/contracts/schema/contract.v1.json` 与 `web/src/api/contract.gen.ts`；
4. **`CONTRACT_VERSION` 保持 1**（只增不改语义；未改现有端点/事件）；`/api/contract` 的 `schemaDigest` 会变化 → 更新依赖摘要的测试/发布四元组（`--check` 必须 exit 0）；
5. 不新增 SSE 事件类型（批量进度走轮询），避免改动现有事件契约。

音频 URL：与现有 `/api/audio/...` 一致，由 `require_token` 保护，前端 `fetch` 带 `X-Contract-Version` 与 token 取 blob 播放（沿用 `web/src/audio/engine.ts` 的取流方式）。

## 9. 前端设计

### 9.1 导航与页面

- `web/src/app/navigation.ts`：`AppView` 增加 `'studio'`；`NAV_ITEMS` 增加 `{key:'studio', label:'配音', icon:'🎙'}`；hash 支持 `#/studio` 与 `#/studio/<projectId>`；`parseHash/buildHash/activeNavKey` 相应扩展；现有 4 个视图行为不变。
- `web/src/App.vue` 挂载 `StudioPage`（lazy import 同现有页面方式）。
- `web/src/views/StudioPage.vue` 子组件（`web/src/components/studio/`）：
  - `StudioHome.vue`：项目列表 + 新建（标题 + 粘贴文本 + 字数/行数预估）+ 打开；
  - `StudioHeader.vue`：标题、保存状态、批量渲染、播放全部、导出、角色面板开关；
  - `StudioRoles.vue`：角色列表（色标、名字、音色方式/音色、状态），新建/编辑/删除；音色候选样本试听与选择；
  - `StudioLines.vue`：虚拟滚动行列表；每行：序号、角色色点+角色下拉、文本（可原地编辑）、状态图标/时长、试听、锁定；选中高亮；未分配/失败/过期有明确标记；
  - `StudioInspector.vue`：选中行参数表单（见 9.2）；
  - `StudioTimeline.vue`（M1 简化）：按 `duration_ms` 比例渲染片段条（角色色）+ 句间静音；点击定位行；M2 再加播放头；
  - `StudioTakes.vue`：生成历史（时间、参数摘要、试听、选回、删除）；
  - `StudioExportDialog.vue`：格式选择、范围、自动重渲染提示、下载链接；
  - `StudioPlayer.vue`（或复用 store）：单句试听 + 从选中行顺序播放到结尾（每句取选中 take 的 audio；不等待整段导出）。
- 状态：`web/src/stores/studio.ts`（Pinia）：`projects, project, selectedLineId, jobs, audio`；编辑采用「本地即时更新 + 400ms 防抖 PATCH」；服务端返回覆盖本地（含 `stale` 状态）；切换项目时取消旧请求/丢弃过期响应（用请求序号或 AbortController）。
- 类型：直接用 `contract.gen.ts` 生成类型 + `api/types.ts` 辅助；`api/client.ts` 复用现有 fetch/鉴权/契约头封装；新增 `api/studio.ts` 函数。

### 9.2 检查器（一行参数）

| 控件 | 表达 | 说明 |
|---|---|---|
| 角色 | 下拉（旁白+项目角色）+「新建角色…」 | 改角色影响音色与色标 |
| 音色 | 显示角色当前音色（preset/设计/克隆）+ 快捷跳转角色面板 | 音色是角色级，不是句级（句级只覆盖情绪/音高/语速/音量/停顿/标签）；与需求一致 |
| 情绪标签 | 多选 chip（最多 3），词表来自 §6.3 | 自定义文本输入在「表演指导」 |
| 情绪强度 | 滑杆 0.5–1.8（步 0.1，默认 1.0） | 显示 轻/正常/强 |
| 表演指导 | 多行文本（≤120 字） | 自由自然语言（导演式） |
| 音高偏移 | 步进/滑杆 -6.0 … +6.0 st（步 0.25），显示 `+2.00 半音` | 本地后处理；旁注「整句移调，保持时长」；超出 ±4 提示失真风险 |
| 语速 | 滑杆 0.5–2.0，显示倍率与 `%` | 指令近似（PoC 决定实现，UI 不暴露实现细节） |
| 音量 | 滑杆 -12 … +6 dB | 本地后处理 |
| 停顿 | 前/后毫秒（0–3000，步 100） | 本地拼接 |
| 行内标签 | 在文本末尾可插入标签？——M1：提供「插入标签」下拉在文本光标处插入 `（叹气）` 等，内部转为 `inline_tags` 锚点；列表展示可删除 | 原文与标签分离存储 |
| 按钮 | 试听（当前参数）、重置参数、应用并重生成（PATCH + render） | 参数修改只在失焦/防抖后保存，不自动调用 API 合成 |

- 生成状态呈现：`pending` 灰点、`ok` 绿点+时长、`stale` 橙点（参数/文本已改，需重生成）、`failed` 红点+错误悬浮；锁定图标；渲染中 spinner。
- 试听一句用当前选中 take；若参数修改为 stale，试听前提示「将使用新参数重新生成」或先保存后合成（设计：编辑器「试听」总是保存参数后调 render，若参数未变则命中缓存，不浪费调用——天然满足「试听即合成」；提供「仅试听旧版本」次要入口）。

### 9.3 交互状态

- 保存：PATCH 成功返回行；防抖 400ms；失败保留本地草稿并显示错误条（不丢编辑）。
- 脱敏：不在 UI 或日志展示 API key；显示「MiMo 已配置」状态（从 settings 的 has_mimo_api_key 读取）。
- 首次新建/渲染提示：项目文本会发送至 MiMo 云端（`确认` 后继续；可在项目设置显示）。
- 键盘：↑/↓ 选行；空格试听；`L` 锁定；`Ctrl+Enter` 保存并重生成。

## 10. 安全、隐私与运维

- **外发边界**：Studio 只把用户输入的**句文本/标签/角色描述/音色样本**发送到 `api.xiaomimimo.com`（用户已启用 MiMo 并接受）；LLM 标注发送到用户配置的 LLM 端点（与现有书分析同一设置）。不外发到其他地址；不带书内容/凭据到搜索或遥测。
- **凭据**：只读 `mimo_api_key`（`secret_store`/`settings_service`）；不在日志/错误消息/URL/导出里出现；样本 base64 不落日志。
- **文件系统**：所有落盘路径在 `get_app_data_dir()` 的 `studio/` 或 `cache/studio/` 下；对项目/角色/导出 id 做严格校验（uuid/白名单），下载端点解析后校验绝对路径位于导出目录内（防路径穿越）。
- **输入限制**：项目文本 ≤ 200,000 字符；行文本 ≤ 200 字（切句保证）；标签 ≤ 24 字；参数按 §4.1 范围；上传样本类型白名单（wav/mp3）、大小 ≤ 8 MB（base64 后 ≤ 10 MB，契约字段 max_length=12,000,000）、时长 5–30 s（M2 实现用 ffmpeg 归一为 24kHz mono s16 后按 WAV 帧数/采样率计算；生成样本 0.05–30 s）。
- **缓存/磁盘**：`cache/studio` 独立配额（复用 CacheManager 的 `max_size_mb`，默认 500 MB）；项目/导出文件不自动清理；M2 已加「清理 Studio 缓存」(`DELETE /api/studio/cache` + 首页按钮，只删 `cache/studio` 的 wav 并返回删除数/释放字节)；删除项目/角色同时清理候选样本。
- **日志**：只记 id/耗时/状态/错误码；不记文本/标签内容？标签与错误信息可能含用户文本（如上游错误回显）——错误入库前截断并去换行处理；日志不打印请求体。
- **并发**：渲染器进程内单例 + key 锁；批量任务仍为单线程串行（M2 增加取消，当前句完成后停，终态 `cancelled`；未实现并发 2）；LLM 标注每批 ≤40 句、请求内串行，全部成功后单事务落库；雷同请求去抖仍由缓存键 + force 唯一文件名保证。
- **兼容**：Studio 的数据表与缓存目录不影响现有书籍/播放/分析功能；schema 13 需要旧代码拒绝打开新库（现有约定）；发布前跑全量测试与无 Qt 检查。

## 11. 验证与测试计划

**单元（pytest，不触网）**
- `tests/studio/test_splitter.py`：段落/引号/对白切句、句末标点、引号内句号不切、超长句、坐标可回写、重切保留锁定行、最大文本限制。
- `tests/studio/test_params.py`：参数默认值省略、越界拒绝、标签去重、inline_tags 排序、`cache_params` 稳定性（同参数键相同/改任意语义字段键变化/`sample_path` 不影响键、`sample_hash` 影响键）。
- `tests/studio/test_tts_client.py`（httpx MockTransport）：三种模式请求体与消息顺序、`(标签)` 前缀/行内标签拼接、`optimize_text_preview=false`、样本 base64 大小校验/10MB 拒绝、429 重试与 4xx 不重试、响应缺 audio 报错、凭据不落日志。
- `tests/studio/test_pitch_shift.py`：ratio 公式（-12..+12）、`pitch_st=0` 跳过、ffmpeg 参数拼装、失败（非零退出/空文件）抛错；有 ffmpeg 时才跑的集成用例校验时长/输出有效（无 ffmpeg skip）。
- `tests/studio/test_renderer.py`：缓存命中不调 client；`force` 新 take；参数变 → stale；失败置 failed 且保留旧 audio_key；并发同 key 只合成一次。
- `tests/studio/test_exporter.py`：静音拼接、seq 顺序、WAV 格式规整、MP3 走 mock 转换、时间轴 JSON 的 start/end 与时长一致、autoRender 缺行时先渲染。
- `tests/studio/test_store.py`：迁移 v11→v12 幂等、CRUD、删除级联、索引/排序、未知 id。
- `tests/studio/test_studio_api.py`（TestClient + mock tts client）：全链路（建项目→切句→改参数→渲染→takes→export→下载）；鉴权 401；契约头；404/409/422；locked 与 split 保护。

**契约/前端**
- `python scripts/gen_web_contract.py --check` → exit 0；`tests/test_contracts.py` 通过（新端点路由覆盖、schema/TS 冲突检查）。
- `web`: `stores/studio.test.ts`（防抖保存、stale 状态、选中行、渲染轮询）、`StudioPage.test.ts`（列表/检查器交互、参数修改保存、试听调用）、`StudioInspector.test.ts`（范围校验与禁用态）、`StudioExportDialog.test.ts`；`npm run typecheck`/`npm run test`/`npm run build`。

**真实链路（P0，不进默认测试）**：见 §12。所有默认测试用 mock，不依赖网络/API key。

**回归门槛（每个提交/批次）**：全量 `pytest -q`（当前基线 657 passed / 1 skipped）全绿；契约 `--check` exit 0；`vitest`/`vue-tsc -b`/`vite build` 通过；现有阅读器、分析、缓存测试零回归。

## 12. P0 真实模型验收批次（与 P6-03 遗留合并）

> 依据：P6-03 报告记录本地 `qwen2.5:7b-instruct` 单章全判未知、`flint:40b` 超 2 分钟预算、云端未调用；用户决定本次与编辑器 PoC 同批执行。

**前置条件（需用户提供/确认）**：
- 云端 LLM：`llm_mode=cloud` + `llm_endpoint` + `llm_api_key` + `llm_model`（或设置环境变量 `XMOD_LLM_*`；`scripts/run_eval.py` 已支持 `--llm-mode cloud --llm-endpoint --llm-api-key --llm-model`）；
- MiMo API key（项目设置 `mimo_api_key`；确认额度与账户状态）；
- 报告不允许出现 key/凭据；只记录模型名、endpoint 域名、时间、统计值。

### 12.1 批次 A：P6-03 真实模型对照（补遗留）

命令（仓库根目录，venv python；密钥从环境变量注入，不写进命令历史/报告）：

```powershell
$env:XMOD_LLM_MODE = "cloud"; $env:XMOD_LLM_MODEL = "<模型>"
$env:XMOD_LLM_ENDPOINT = "<endpoint>"; $env:XMOD_LLM_API_KEY = "<由用户本机设置>"
.venv\Scripts\python.exe scripts\run_eval.py --llm-mode cloud --llm-model <模型> --no-gate
.venv\Scripts\python.exe scripts\run_eval.py --llm-mode cloud --llm-model <模型> --no-gate --no-facts
.venv\Scripts\python.exe scripts\run_eval.py --llm-mode cloud --llm-model <模型> --no-gate --no-events
.venv\Scripts\python.exe scripts\run_eval.py --llm-mode cloud --llm-model <模型> --no-gate --no-relationships
```

记录并写入 `docs/reports/refactor/P6_03_REAL_MODEL.md`：
- 每组：JSON 解析失败次数、`chunks_done`、`unknown_speaker_rate`、`speaker_accuracy`、`dialogue_coverage`、耗时、token/费用（若返回 usage）、错误原文摘要；
- 结论：facts/events/relationships 三项在真实模型下的收益/成本判断（维持默认或改判；改判须有数字）；回写 `DEVELOPMENT_PLAN.md` P6-03 落地事实与遗留。
- 验收：四组完成且每组 chunk 全部处理（或明确记录失败原因）；报告含数据表与结论；不改动 `run_eval.py` 门禁阈值。

### 12.2 批次 B：MiMo 编辑器 PoC（`scripts/studio/poc_mimo_tts.py`，新增，不纳入 pytest）

| 编号 | 实验 | 采样 | 判据（记录实测） |
|---|---|---|---|
| P1 角色音色 | 同一描述 voicedesign×5 句 vs 用 voicedesign 样本的 voiceclone×5 句 | 固定文本 + 1 段多句 | 听测同一人一致性 1–5 分；voiceclone ≥4/5 选为默认流程，否则选 preset 回退 |
| P2 情绪可感 | 同角色 5 情绪×3 次（`(风格)` 前缀 + user 指令） | 平静/悲伤/愤怒/温柔/耳语 | ≥4/5 情绪可区分；同一句 3 次情绪稳定；音色无明显漂移 |
| P3 行内标签 | `（叹气）（轻笑）（苦笑）（语速加快）（沉默片刻）` 每类 3 次 | 同一句文本 | 可听到效果；标签文字被念出率=0；记录无效标签清单 |
| P4 语速 | `rate` 0.8 / 1.0 / 1.25：指令 vs 本地 `atempo` 后处理 | 同一句 | 实测时长比与目标误差；自然度评分；定默认实现与 UI 范围 |
| P5 半音偏移 | `pitch_st` ∈ {-4,-2,+2,+4} st，rubberband `formant=preserved` vs `shifted` | 同一句 | 时长变化 ≤20 ms；F0 比与 `2^(st/12)` 偏差 ≤1.5%；自然度≥4/5；定 `formant` 与 UI 上限 |
| P6 稳定性/成本 | 30 句（5–60 字混合）：耗时 P50/P95、失败/429 次数、返回采样率/声道/时长一致性、base64 大小、重试情况 | — | 记录数字与失败样本；定单句字符上限与并发默认值 |

产物：
- `docs/reports/studio/P0_MIMO_POC.md`（数据表 + 结论 + 复跑命令，命令不含 key）与 `docs/reports/studio/P0_MIMO_POC.json` 原始数据；
- 更新本方案 §5.2/§5.4 的最终默认值（音色流程、rate 实现、pitch 参数/上限）；
- 听测记录：至少一份可复现的试听样本目录（本地，不入库）。

**批次顺序**：先 A（验证 LLM 可用与成本）再 B（TTS）；两批可同日执行但互不阻塞。完成判据：两份报告 + 方案默认值回写 + 用户确认。

## 13. 实施任务拆分（建议提交粒度，不承诺排期）

> 状态（2026-12-30）：**M1（S-01…S-11）已完成**，落地事实与验证见 §16/§17；**P0 已执行**（批次 B MiMo PoC 完成；批次 A P6-03 真模型已跑但模型质量不足），结果与待办见 §18 及 `docs/reports/studio/P0_MIMO_POC.md`、`docs/reports/refactor/P6_03_REAL_MODEL.md`；**M2（S-12…S-16）已完成**（§21/§22、`docs/reports/studio/M2_IMPLEMENTATION.md`）；M3 未开始。

**P0（验证）**
- P0-1 批次 A：P6-03 真实模型对照报告与文档回写（§12.1）。
- P0-2 批次 B：MiMo PoC 脚本/报告（§12.2）。
- P0-3 回写方案默认值（音色策略、rate、pitch 参数）。

**M1（可用编辑器）**
- S-01 迁移 v12 + `studio_store` + 迁移/CRUD 测试。
- S-02 `StudioLineParams` 归一化/指纹 + DTO/pydantic 契约模型 + 注册（不改旧模型）。
- S-03 切句器（确定性、对白/旁白、坐标、重切保留）。
- S-04 MiMo Studio client（三模式请求构造、标签拼接、重试、mock 测试）。
- S-05 `pitch_shift.py`（rubberband、音量）+ 单测。
- S-06 渲染器（缓存复用/指纹、takes、状态机）+ 测试。
- S-07 导出器（拼接/时间轴/MP3/WAV）+ 测试。
- S-08 Studio API 端点（全部 M1 表）+ 全链路 API 测试。
- S-09 生成契约产物/TS 类型；更新受摘要影响的测试/发布四元组。
- S-10 前端：导航 `#/studio` + 项目列表/新建 + 行列表 + 检查器 + 试听 + 导出（含 vitest/typecheck/build）。
- S-11 文档：MODULES/README 变更说明；用 mock 的完整验证记录（pytest/vitest/契约/build 输出）。

**M2（多角色与生产完善）**
- S-12 LLM 标注（`labeler.py` + `/label` + UI 按钮 + 人工保护）。
- S-13 角色音色流程：`design-samples` / 上传样本 / 选样固化（voiceclone）+ UI。
- S-14 批量渲染后台任务 + 轮询 + UI 进度 + 取消（可选）。
- S-15 生成历史 UI 完善、行内标签编辑器、时间轴/SRT 导出、`autoRender` 冲突处理完善。
- S-16 缓存清理/删除项目/限额与错误路径收口。

**M3（可选，不阻塞）**
- S-17 书章节导入（复用现有章节/角色/情绪数据）、独立 SSE 进度端点、导出响度归一、批量参数应用（选中多行）。

每个任务完成时必须：有对应测试或可复现证据；更新本方案/文档中的变更；`git` 工作区干净。

## 14. 风险与未决

| 风险/未决 | 影响 | 应对/决策点 |
|---|---|---|
| MiMo 模型迭代/下线 | 接口/模型名变更导致编辑器不可用 | `tts_client` 集中模型名与请求构造；P0 记录版本；文档提示；模型名可配置常量（非设置页） |
| voicedesign 跨句音色漂移 | 角色声音不一致 | PoC ①；默认走「样本固化 + voiceclone」；preset 回退 |
| 指令控制情绪/语速不精确 | 用户觉得「调了没变化」 | 参数能力如实标注；PoC ②④ 定边界；语速可切本地后处理；UI 用「近似」提示；生成历史重 roll |
| 同参数重生成结果不同 | 不可复现 | 生成历史 + 锁定；文档/UI 说明非确定性；缓存命中同参数不重调（除非 force） |
| rubberband 听测/失真 | 半音偏移不自然 | PoC ⑤ 听测：±4 起不可接受 → UI 限 ±2 并提示（§20）；默认 formant=preserved；可退回 ffmpeg `asetrate+atempo` |
| 费用与限流 | 批量渲染成本、429 | 句级缓存；并发 2；提示句数；错误退避；不自动批量调 LLM 标注 |
| 隐私/外发 | 文本/样本发往云端 | 显式提示；只用用户配置的 MiMo；日志脱敏；报告不含文本/凭据 |
| 外部样本合规 | 上传声音克隆他人声音 | 仅用户本地上传；UI 提示「仅使用你有权使用的声音」；M1 不做公开分享 |
| 文本长度/上下文 | MiMo 单句限制未知 | P0-6 测 5–60 字；切句上限 200 字保护；异常报错 |
| 纯云端依赖 | 无网络/额度耗尽不可用 | 行状态 failed 明确报错；保留原文与参数，恢复后可批量重跑；不做本地降级（用户已选纯云端） |
| 契约摘要变化 | 发布校验/测试可能失败 | S-09 统一更新；`--check` 必须 exit 0；`CONTRACT_VERSION` 不升 |
| 与阅读器缓存混淆 | 误清理/误用缓存 | 独立 `cache/studio/` 命名空间与独立 CacheManager 实例；不触碰 `cache/` 根 |
| 未决 | 待 P0 后定 | ① 角色音色默认流程；② rate 默认实现（指令 vs atempo）；③ rubberband formant 取值与 UI 半音上限；④ 单句字符上限与批量并发；⑤ 是否允许用户上传外部样本（方案已含，可砍）。**P0 后状态（2026-12-30，含听测回填 §18.4 与 §20 改码；M2 完成见 §21）**：① voiceclone 默认已确认（5/5 vs 2/5），M2 已实现试音/上传/选样固化流程；② 语速双模式已实现（`atempo` 默认 + `instruction` 可选，voicedesign 回退 atempo）；③ preserved 默认、UI 半音缩至 ±2 已改码；④ 行上限 200 + 建议≤100，批量仍串行（M2 增取消）；⑤ M2 已实现 voicedesign 试音 + 上传 WAV/MP3 选样；情绪/标签听测不达标，M2 增 LLM 标注与人工保护，听感改进仍待重测。 |

## 15. 参考

- 前置评估：`docs/research/TTS_STUDIO_EVALUATION.md`
- MiMo TTS 文档（风格/标签/设计/克隆）：https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5
- MiMo 模型列表：https://mimo.mi.com/docs/zh-CN/quick-start/summary/model
- MiMo 文档全文（本轮核对 voiceclone/voicedesign 规格用；下载自 `https://mimo.mi.com/llms-full.txt`，临时文件不入库）
- ffmpeg rubberband 滤镜（本机 `ffmpeg 8.0.1-full` 含）：`ffmpeg -h filter=rubberband`
- 本仓库现状依据：
  - 驱动：`src/tts_engine/drivers/mimo_driver.py`（voicedesign `optimize_text_preview:false` 已用）
  - 缓存键：`src/tts_engine/cache_manager.py::get_cache_key`（`v|driver|voice|params|text`；speed 不入键）
  - 切句基础：`src/text_processor/dialogue.py::extract_spans`
  - 角色音色描述：`src/character_engine/voice_design.py`
  - LLM 路由：`src/analysis_pipeline/analyzer.py::make_llm_caller`
  - 契约：`src/server/contracts/`、`scripts/gen_web_contract.py`、`docs/contracts/schema/contract.v1.json`
  - 迁移：`src/storage/migrations.py`（M1 起 `CURRENT_VERSION=12`，`_migrate_v12` 建 studio_* 五表；M2 起 `CURRENT_VERSION=13`，`_migrate_v13` 增来源列并回填）
  - 前端导航：`web/src/app/navigation.ts`（M1 起 5 视图：shelf/tasks/studio/settings/reader）
  - 评估遗留：`docs/reports/refactor/P6_03_EXTRACTION_ABLATION.md` §4/§5
  - P0 结果：`docs/reports/studio/P0_MIMO_POC.md` / `.json`（MiMo 批次 B）、`docs/reports/refactor/P6_03_REAL_MODEL.md` / `.json`（P6-03 批次 A）

## 16. M1 实现记录（2026-12-28 落地事实）

> 状态（截至 2026-12-28）：S-01…S-11 完成；P0 随后于 2026-12-30 执行，结果与待办见 §18。

| 项 | 落地 |
|---|---|
| 迁移 | `src/storage/migrations.py`：`CURRENT_VERSION=12`，`_V12_TABLES` 建 `studio_projects/roles/lines/takes/exports`（含索引）；v11→v12 幂等升级；旧库 `>12` 仍按原规则拒绝 |
| 新包 | `src/studio/`：`params.py`、`splitter.py`、`store.py`、`tts_client.py`、`pitch_shift.py`、`renderer.py`、`exporter.py`、`service.py`、`errors.py`；`pyproject.toml` 包清单加 `studio*` |
| 参数模型 | `StudioLineParams`（`studio/params.py`，同时是契约 DTO 来源）；默认值不落存储、不进指纹；边界：pitch −12..+12（M1 UI ±6、步长 0.25；2026-12-30 起 UI ±2，见 §20）、rate 0.5–2.0、volume −12..+6 dB、pause 0–3000 ms、tags ≤3×16 字、inlineTags ≤20×24 字、行文本 ≤200 字、项目文本 ≤200,000 字符；2026-12-30 增补 `rateMode`（默认 `atempo`） |
| 缓存指纹 | 实现取「实际发送内容」口径：M1 为 `{studioRev, postRev, model, user, assistant, pitchSt, volumeDb[, sampleHash][, rate]}`；**2026-12-30 起（§19）** `rate` 对所有模式入指纹（本地 atempo）：`{studioRev, postRev, model, user, assistant, pitchSt, rate, volumeDb[, sampleHash]}`（`build_cache_fingerprint`）；`user`=voicedesign 描述或表演指令（不含语速），`assistant` 含 `(标签)` 前缀与行内标签；路径/base64 不入指纹（voiceclone 用 sampleHash）。缓存独立 `cache/studio/`（`CacheManager(file_ext="wav")`） |
| MiMo 接入 | `MiMoStudioClient`：preset/voicedesign/voiceclone 三种 payload（`build_payload`）；voiceclone 样本 `data:audio/{wav,mpeg};base64,…`（≤10MB base64）；`optimize_text_preview=false`；仅 429/5xx/超时/连接重试（1s/2s/4s）；4xx 立即失败；key 每次从设置读取、不进日志/请求体 |
| 音色模式 | 角色面板与 `POST /roles` 在 M1 只开放 preset / voicedesign（voiceclone 请求返回 400「M2 提供」）；**渲染器已完整支持 voiceclone**（sample_hash 校验、data URI，测试覆盖），待 M2 样本流程接入；voicedesign 模式不发送强度/指导（指纹也不变），检查器置灰并提示；**语速自 2026-12-30 起对所有模式走本地 atempo（检查器不再禁用 rate）** |
| 半音偏移 | 本地 ffmpeg rubberband：`pitch=2^(st/12):tempo=1:formant=preserved:pitchq=quality` + 音量 `volume=dB`；M1 `pitchSt=0 && volumeDb=0` 跳过后处理；**2026-12-30 起** 追加语速 `atempo=<rate>`（顺序 volume → rubberband → atempo；三者全默认时跳过后处理），失败显式报错并置 `failed`（保留旧 `audio_key`）；测试断言时长漂移 ≤20 ms、+2/−4 半音 F0 比 5% 内、atempo 时长比 ±3%（缺 ffmpeg/rubberband 时跳过集成用例） |
| 切句 | 复用 `extract_spans(min_quote_len=1,min_span_len=1)`；引号/标点残片不单独成行且去掉对话外层引号；>200 字先软标点后硬切；坐标相对规范化全文；`plan_split` 复用来保留锁定行（未匹配的锁定行移到末尾） |
| 规则分角 | 旁白行默认绑「旁白」；对白未分配（NULL）渲染时回退旁白音色；新建/改名角色或重新切句时按「最近提到的角色名/别名」绑定未分配且未锁定的对白行，已生成行标 `stale`；LLM 标注留 M2 |
| API / 契约 | `/api/studio/*` 22 个路由（含 3 个二进制端点：行音频、take 音频、导出下载）；`contracts/models_studio.py` + `studio` 契约组；**CONTRACT_VERSION 保持 1**；产物重生成后 M1 时 `version=1 digest=21dee498242a748f`（2026-12-30 增补 `rateMode` 后为 `7914266208645332`，见 §20）；`tests/test_contracts.py::ROUTE_EXEMPTIONS` 加 3 个二进制路由；`registry._endpoint_modules` 与 app include 已接 studio |
| 前端 | 导航新增「配音」（`#/studio`）；`StudioPage`（项目列表/新建/编辑器）+ `StudioRolesPanel` + `StudioLineList` + `StudioInspector` + `stores/studio.ts`（400ms 防抖保存、乐观 stale、批量轮询、导出）+ `api/studio.ts`、`apiPatch`；试听用 `withToken` + `new Audio`；检查器按角色模式置灰/限幅；试听/重生成/导出前强制 flush 未保存参数 |
| 批量渲染 | 单进程内存任务表（OrderedDict，上限 20）+ 每任务一个 daemon 线程**串行**渲染（设计写并发 2；M1 实装 1，避免触发 429）；跳过锁定行；前端轮询 `GET /studio/jobs/{id}`；任务不持久化（重启后按行状态重跑） |
| 导出 | 目标格式 24 kHz mono s16le WAV；行音频格式不符先经 ffmpeg 规整；静音按毫秒采样写入；MP3 复用 `audio_converter.wav_to_mp3`；文件在 `studio/exports/<pid>/<eid>.<ext>`，DB 存相对路径；`export_file` 以 commonpath 校验防穿越 |
| 测试 | 新增 `tests/test_studio_*.py`（9 文件）与 `tests/fixtures/studio.py`；`tests/test_contracts.py` 豁免表更新；前端新增 `stores/studio.test.ts`、`app/studioParams.test.ts`、`components/studio/*.test.ts`、`views/StudioPage.test.ts` |
| 文档 | `README.md`、`docs/MODULES.md`、`docs/RELEASE.md`、`docs/contracts/REFACTOR_CONTRACTS.md`、本方案与评估文档联动更新 |

**与设计稿的偏差（均为收敛范围，不改变接口语义）**：
1. 缓存指纹字段按「实际发送内容」命名（见上），而非 §4.2 草图的 `emotion_tags/style_tags/...` 拆分；语义等价且避免 voicedesign 下无效字段造成无谓换键。
2. 批量渲染单线程串行（原设并发 2）；M2 可加 `DELETE /jobs` 取消与并发设置。
3. M1 未提供 voiceclone 样本生成/上传 UI（`design-samples`/上传 API 留 M2，与 §13 S-13 一致）；接口显式拒绝而不是静默降级。
4. `rate` M1 只用 MiMo 指令表达，未接后处理 `atempo`；**2026-12-30 已按 P0 ④ 结论改为本地 atempo（见 §19）**；`pitchSt` 已用 rubberband 落地。

## 17. M1 验证记录（2026-12-28）

| 项 | 命令 | 结果 |
|---|---|---|
| Python 全量 | `.venv\Scripts\python.exe -m pytest -q` | **771 passed, 1 skipped**（exit 0；基线 657 passed/1 skipped，新增 114 条） |
| 契约产物一致 | `.venv\Scripts\python.exe scripts\gen_web_contract.py --check` | exit 0，`version=1 digest=21dee498242a748f`（M1 时值；现 digest 见 §20） |
| 前端单测 | `npm --prefix web run test` | 29 文件 / **199 条通过**（基线 153 条，新增 46 条） |
| 前端类型检查 | `npm --prefix web run typecheck` | exit 0（`vue-tsc -b`） |
| 前端生产构建 | `npm --prefix web run build` | exit 0（2758 模块，约 4 s） |
| 迁移/回退 | `tests/test_studio_store.py`、`tests/test_migration_acceptance.py`、`tests/test_rollback.py` | v11→v12 升级、12 个迁移点故障重入、快照/回退全过 |

- 环境：Windows 11、Python 3.11、ffmpeg 8.0.1-full（含 rubberband）、Node + 已装 `web/node_modules`。
- 默认测试不触网：MiMo 请求用 `httpx.MockTransport` 与假客户端覆盖；真实云端调用属 P0 批次（未执行）。
- 回归基线：原有 657 passed/1 skipped 全绿；4 条硬编码 `schema=11` 的迁移/回退测试改为引用 `CURRENT_VERSION`（现为 12）。
- git：M1 改动已提交（2026-12-30，3 个提交：`d46d348` 后端/schema/契约、`1b3b6ea` 前端、`3ea8dd3` 文档）；未改任何已发布产物。

## 18. P0 真实模型验收结果（2026-12-30）

> 详细报告与原始数据：`docs/reports/studio/P0_MIMO_POC.md`、`docs/reports/studio/P0_MIMO_POC.json`、`docs/reports/refactor/P6_03_REAL_MODEL.md`、`docs/reports/refactor/P6_03_REAL_MODEL.json`。

### 18.1 批次 B：MiMo TTS PoC（完成）

- 脚本：`scripts/studio/poc_mimo_tts.py`；听测样本 91 个 WAV 在本地 `dist/studio-poc/samples/`（gitignored）；缓存按 `model/user/assistant/voice/replicate` 复用。
- 调用：最终数据集 81 个样本；累计 130 次真实调用（含修正重复实验口径前的 46 次），0 失败、0 次 429。
- 关键结果：
  - P1：voicedesign 同描述 5 次 F0 CV 9.1%（225.7–294.8Hz）；voiceclone（样本=voicedesign r1）F0 CV 3.3%，延迟中位 4.7s、最长 36.3s。
  - P2：5 情绪 ×3 时长均值 2613–3147ms，同情绪存在漂移（平静 2560/2560/3200）；可区分度待听测。
  - P3：5 标签 ×3 时长 2240–2400ms vs 基线 2400ms，无可测时长效应；标签泄漏待听测/ASR。
  - P4：指令 rate 0.8 → 时长比均值 1.642×（目标 1.25×），rate 1.25 → 0.864×（目标 0.8×），且同请求自漂移（rate=1.0 出现 1.0/1.148/1.0）；本地 atempo 误差 ≤0.11% → **rate 改用本地 atempo**。
  - P5：±2/±4 半音、preserved/shifted 8 变体：时长漂移 ≤8ms，逐帧对齐 F0 比误差 0.33%–1.34%（≤1.5% 目标）→ 指标达标；自然度与 formant 选择待听测。
  - P6：30/30 成功；耗时 p50 2.25s / p95 4.88s；返回全为 24kHz mono s16；音频时长约 184.6ms/字。

### 18.2 批次 A：P6-03 真模型对照（已执行，未形成收益结论）

- 配置：cloud / `https://api.deepseek.com/chat/completions` / `deepseek-flash`；全本 test-novel-a（100 章、28 条 GT、59 chunks），4 组：基线、`--no-facts`、`--no-events`、`--no-relationships`。
- 结果：4 组 speaker_accuracy 均 0.053、dialogue_coverage 0.679、scene_accuracy 0.474；chunks_done 59/58/58/57（有 1–2 个 attempt failed，非确定性；JSON 修正重试 2–6 次）；知识行数：关 facts → facts=0，关 events → events=0，关 relationships → relationships=0（开关端到端生效）；基线 relationships 64、facts 92、events 99。
- 判定：模型归属质量远低于门禁（0.053 vs 0.95），无法区分开关收益；**P6-03「真实模型效果对照」仍未完成**，保留清单/默认不变；需换合格模型复跑（命令与数据见报告）。

### 18.3 P0 后的默认值与待办（2026-12-30 听测回填后）

- 音色：**确认默认流程「voicedesign 选样 → voiceclone」**；听测同一性 voiceclone 5/5、voicedesign 2/5（用户：5 次都不一样）。M2 实现样本流程。
- 情绪/行内标签：**听测不达标**——5 情绪可分辨仅 1/5（基本都像平静；稳定性 3–4、轻微音色漂移）；标签文字泄漏 0/15（达标）但可听效果均值 2.0（叹气1/轻笑3/苦笑2/语速加快3/沉默片刻1）。现实现只作弱提示、不宣称强情绪控制；M2 重做/复测（更强提示、情绪化样本文本、精简弱标签、必要时 ASR 检查）。
- 语速：**双模式（已改码，§19/§20）**——`rateMode=atempo` 默认（本地后处理，时长精确，听测自然度 3–4/5）；`rateMode=instruction` 可选（MiMo 指令，听测自然度 4/5、5/5，但时长误差大且 `p4_instr_1_25_r3.wav` 存在吞字/读错；voicedesign 无法发指令 → 自动回退 atempo）。
- 半音：formant preserved/shifted 听测无偏好（both_bad），保持 `preserved` 默认；±2 自然度 2–3/5、±4 1–2/5，±4 不可接受（用户：4 档开始就不可接受）→ 自然度目标 ≥4/5 未达标。**UI 半音范围已按用户确认缩至 ±2 并改码（§20）**；服务端仍允许 ±12；检查器提示 ±4 起不可接受。
- 其余：行硬上限 200 字 + UI 建议 ≤100 字；批量 M1 串行保留（2 并发可接受）。
- 待办：换合格模型复跑 P6-03 四组；M2：voiceclone 样本流程、情绪/标签改进与复测、LLM 标注等。

### 18.4 听测回填（2026-12-30，原始 `docs/reports/studio/listening_scores.json`）

- **P1** 同一人：voicedesign **2/5**，voiceclone **5/5**，偏好 voiceclone；备注「voicedesign的5组听起来都不一样」。
- **P2** 情绪（可辨识/稳定）：平静 4/4、悲伤 1/4、愤怒 2/3、温柔 3/4、耳语 3/3；可明确分辨 **1/5**；音色漂移 slight；备注「基本上听起来都是平静的情绪」。
- **P3** 标签（可听效果/文字是否念出）：叹气 1/no、轻笑 3/no、苦笑 2/no、语速加快 3/no、沉默片刻 1/no；文字泄漏 **0/15**。
- **P4** 语速自然度（指令/atempo）：0.8 → **4/3**（偏好指令）；1.25 → **5/4**（偏好指令）；备注「p4_instr_1_25_r3.wav有问题，吞字和读错字」。
- **P5** 半音自然度（preserved/shifted）：−4 3/3、−2 3/3、+2 2/2、+4 2/1；formant 偏好 **both_bad**；±4 可接受？**no**；UI ±6 选择 **shrink**；备注「4档开始就感觉不可接受了」。（用户随后确认 UI 缩至 ±2，已改码 §20。）

## 19. P0 后代码变更：rate 改为本地 atempo（2026-12-30）

> 后续（同日听测回填后）：用户选择语速双模式并把半音 UI 缩至 ±2，见 §20（本节保留 atempo 第一步的历史记录）。

依据：P0 ④ 实测（§18.1 / `docs/reports/studio/P0_MIMO_POC.md` §5）——MiMo 语速指令不稳定且率偏差大，本地 `atempo` 误差 ≤0.11%。

| 文件 | 变更 |
|---|---|
| `src/studio/params.py` | `build_style_instruction` 移除语速句子（rate 不进 MiMo 指令）；`build_cache_fingerprint` 将 `rate` 对所有模式（含 voicedesign）入指纹；voicedesign 的强度/指导仍不入指纹；`POST_REV` 保持 1（rate=1 的既有缓存键/语义不变；rate≠1 因 user/指纹变化自然换键，无同键异义） |
| `src/studio/pitch_shift.py` | `build_audio_filter(pitch_st, volume_db, rate=1.0)`：校验 `RATE_RANGE`，滤镜顺序 `volume` → `rubberband` → `atempo=<rate>`；`apply_post_processing(..., rate=1.0)`；三者全默认才跳过后处理；ffmpeg 缺失提示含语速 |
| `src/studio/renderer.py` | 后处理判定与调用带 `params.rate`（`build_audio_filter(pitchSt, volumeDb, rate)` / `apply_post_processing(rate=...)`） |
| `web/src/components/studio/StudioInspector.vue` | voicedesign 下不再禁用 `#rate`（强度/指导仍禁用）；提示改为「语速在本地后处理生效」 |
| `scripts/studio/poc_mimo_tts.py` | P4 固定发射旧版语速指令原文（不依赖产品的新行为），缓存键不变可复现 P0 数据 |
| 测试 | `tests/test_studio_params.py`（指令不含语速、rate 单独不入指令、voicedesign rate 入指纹/强度指导不入指纹、preset rate 影响指纹）；`tests/test_studio_pitch_shift.py`（atempo 滤镜/组合/越界、rate 0.8/1.25 时长比与音高保持、组合后处理）；`tests/test_studio_renderer.py`（rate 走 atempo 且 user 不含语速；voicedesign rate 生效 200→250ms；1.25→160ms）；`StudioInspector.test.ts`（voicedesign 不禁用 rate、提示文案） |

**验证（2026-12-30）**：

| 项 | 命令 | 结果 |
|---|---|---|
| Studio 后端定向 | `pytest tests/test_studio_*.py -q` | **117 passed**（原 114 + 新增 3 条：rate 后处理集成 1、渲染器 rate 2） |
| Python 全量 | `.venv\Scripts\python.exe -m pytest -q` | **774 passed, 1 skipped**，exit 0（345.44s） |
| 前端单测 | `npm --prefix web run test` | 29 文件 / **199 条通过**（修改 voicedesign 断言，未增条数） |
| 前端类型检查 | `npm --prefix web run typecheck` | exit 0 |
| 前端生产构建 | `npm --prefix web run build` | exit 0 |
| 契约 | `scripts\gen_web_contract.py --check` | exit 0，`version=1 digest=21dee498242a748f`（§19 当时值；`StudioLineParams` 字段/边界未变；2026-12-30 增补 `rateMode` 后为 `7914266208645332`，见 §20） |
| P0 数据复现 | `scripts/studio/poc_mimo_tts.py` | `real=0 cached=81 failed=0`（P4 实验请求仍命中旧缓存，证明脚本已固定旧版语速指令） |

**兼容性**：行参数与 DB 无需迁移；rate=1 的既有缓存条目仍命中；rate≠1 的旧指令缓存不再命中（首次重渲染生成新 take 并保留旧 take 供回退）。

## 20. 听测后代码变更：半音 UI ±2 与语速双模式（2026-12-30）

依据：用户 2026-12-30 听测回填（§18.4 / `docs/reports/studio/listening_scores.json`）与确认：
- 半音 UI 范围缩至 ±2（听测：±4 起不可接受；服务端范围仍 ±12，步长 0.25）；
- 语速做双模式：`rateMode=atempo`（默认，本地后处理，时长精确）与 `rateMode=instruction`（MiMo 指令，听感更自然但时长有偏差）；voicedesign 无法发指令 → 自动按 atempo。

| 文件 | 变更 |
|---|---|
| `src/studio/params.py` | 新增 `RATE_MODES` / `RateMode = Literal["atempo","instruction"]`；`StudioLineParams.rateMode` 默认 `atempo`；`normalize_params` 透传；新增 `effective_rate_mode(voice_mode, params)`（voicedesign→atempo）；`build_style_instruction` 仅在 instruction 且 rate≠1 时写「语速比平时快/慢 N%」；`build_cache_fingerprint` 在 rate≠1 时附生效 `rateMode`（voicedesign 回退 atempo → 与 atempo 指纹相同；rate=1 两模式指纹相同） |
| `src/studio/renderer.py` | `atempo_rate = params.rate if effective_rate_mode(mode, params) == "atempo" else 1.0`；instruction 模式不跑 atempo（语速由指令控制） |
| 契约（`src/server/contracts/models_studio.py` 复用参数模型） | `StudioLineParams` 新增可选字段 `rateMode`（`"atempo"` \| `"instruction"`，默认 `atempo`）；**只增字段，CONTRACT_VERSION 保持 1**；重生成 `docs/contracts/schema/contract.v1.json` 与 `web/src/api/contract.gen.ts`，新 `schemaDigest=7914266208645332` |
| `web/src/app/studioParams.ts` | `StudioRateMode`、`FullStudioParams.rateMode`（默认 `atempo`）、`STUDIO_RATE_MODE_OPTIONS`；`STUDIO_PITCH_UI_MIN/MAX = -2/2` |
| `web/src/components/studio/StudioInspector.vue` | 新增 `#rate-mode` 下拉与模式说明；voicedesign 选 instruction 时提示「无法发送指令，实际按 atempo」；半音提示改为「UI 限制 ±2（±4 起不可接受）」；take 摘要显示 `语速 x（atempo/指令）` |
| 测试 | `tests/test_studio_params.py`（rateMode 校验/存储/指令文本/指纹：instruction vs atempo、rate=1 等价、voicedesign 回退同指纹；新增 2 条 + 参数化非法值 1 条）；`tests/test_studio_renderer.py`（instruction 模式 user 含语速且不跑 atempo 时长仍 200ms；voicedesign instruction 回退 atempo 命中缓存不重调；新增 1 条）；`tests/test_studio_api.py`（默认 params 含 rateMode=atempo）；前端 `studioParams.test.ts`/`StudioInspector.test.ts`（fullParams rateMode、±2 裁剪、rateMode 选择与 voicedesign 回退提示；新增 2 条） |

**验证（2026-12-30）**：

| 项 | 命令 | 结果 |
|---|---|---|
| Studio/契约定向 | `pytest tests/test_studio_params.py tests/test_studio_renderer.py tests/test_studio_api.py tests/test_studio_pitch_shift.py tests/test_studio_service.py tests/test_contracts.py -q` | **104 passed** |
| Python 全量 | `.venv\Scripts\python.exe -m pytest -q` | **778 passed, 1 skipped**，exit 0（264.07s） |
| 契约 | `scripts\gen_web_contract.py` / `--check` | exit 0，`version=1 digest=7914266208645332` |
| 前端单测 | `npm --prefix web run test` | 29 文件 / **201 条通过**（新增 2 条） |
| 前端类型检查 / 构建 | `npm --prefix web run typecheck` / `build` | exit 0 / exit 0 |
| P0 数据复现 | `scripts/studio/poc_mimo_tts.py` | `real=0 cached=81 failed=0`（rate=1 参数不受 rateMode 影响，实验缓存键不变） |

**兼容性**：新增字段有默认值，既有行/请求无需迁移（缺省 `atempo`）；rate=1 的行缓存键不变（旧缓存仍命中）；rate≠1 的行指纹新增 `rateMode` 字段（旧缓存不再命中，首次重渲染生成新 take 并保留旧 take；无同键异义）；voicedesign 的 instruction 与 atempo 共享同一新键。

## 21. M2 实现记录（2026-12-30，S-12…S-16）

> 详细变更、逐文件说明与边界见 `docs/reports/studio/M2_IMPLEMENTATION.md`；本节只记录定案与落地事实。

| 项 | 落地 |
|---|---|
| 迁移 | `CURRENT_VERSION=13`，`_migrate_v13` 仅增两列：`studio_roles.source`（默认 `user`）与 `studio_lines.role_source`（默认 `''`）；回填既有角色 `source=user`、已有 `role_id` 的行 `role_source=rule`；v11→v12→v13 链式幂等；`tests/test_studio_store.py` 加 v12→v13 回填用例 |
| LLM 标注（S-12） | `src/studio/labeler.py`：复用 `make_llm_caller`；每批 ≤40 句，严格 JSON；角色按名/别名归一，未知角色自动创建（`source=llm`，预设音色冰糖，项目内上限 32）；情绪清洗 ≤3×16 字去重；**锁定行不发送不改，`role_source=manual` 不改角色，旁白行不改角色**；全部批次成功才单事务落库，失败 502 不写；`POST /projects/{pid}/label`，返回 `{updated, createdRoles, failed, skippedLocked}`；未配置云端 LLM 时 400 |
| 角色样本（S-13） | `src/studio/samples.py`：`design-samples`（MiMo voicedesign，1–5 个候选，默认 3 个 + 默认试听文本）、`upload-sample`（base64 WAV/MP3，≤8MB、5–30s，ffmpeg 归一 24k mono s16）、`select-sample`（候选校验归属 → 固化 `studio/voices/<pid>/<rid>.wav` + sha256 → 角色切 `voiceclone`/`voice_id=rid` → 绑定行 stale → 删候选）、候选音频 GET；`POST /roles` 仍拒绝直接建 voiceclone，PATCH 切 clone 需已有固化样本；编辑面板/上传/试听/选用 UI |
| 批量取消（S-14） | `DELETE /jobs/{job_id}` 设置 `cancel_requested`；任务在每句开始前检查，当前句完成后停止，终态 `cancelled`；已完成/失败任务幂等返回；前端「取消渲染」按钮与 `TERMINAL_JOB_STATES` 更新；仍串行（未启用并发 2） |
| 历史/标签/导出（S-15） | 检查器行内标签位置可编辑（0..原文长度、裁剪、按位置稳定排序）；生成历史显示 createdAt；`GET /exports/{eid}/srt`（`build_srt(timeline)`，序号 + `HH:MM:SS,mmm`）；`StudioExport.srtUrl`；前端提供 SRT 与时间轴 JSON 下载；UI「自动生成」复选框透传 `autoRender`，缺行/锁定冲突 409 已有 exporter/service/API 测试 |
| 缓存清理/收口（S-16） | `DELETE /cache` → `CacheManager.clear_cache()` 后返回 `{removedFiles, freedBytes}`，只清 `cache/studio` wav；首页按钮与结果提示；删除项目/角色同时清理候选样本；导出/样本不自动删除 |
| 契约 | 新增 9 个 DTO（标注 3、样本 5、缓存 1）；`StudioRole.source?`、`StudioLine.roleSource?`、`StudioJob.status` 增 `cancelled`、`StudioExport.srtUrl`；`CONTRACT_VERSION=1` 只增不改；重生成后 `version=1 digest=fcdd3a1663272908`；`/api/studio/*` 由 21 增至 29 个方法+路径（24 条唯一路径；M1 文档写 22 为笔误）；`ROUTE_EXEMPTIONS` 增至 5 个 Studio 二进制端点（行/take/导出下载/SRT/候选样本音频） |
| 前端 | `stores/studio.ts` 增标注/样本/取消/缓存动作；`StudioPage` 增 AI 标注、取消渲染、SRT/时间轴下载、autoRender、缓存清理、样本回调；`StudioRolesPanel` 增样本区与克隆编辑保留；`StudioInspector` 标签位置与 take 时间；角色显示 AI 徽标 |
| 测试 | 新增 `tests/test_studio_labeler.py`（5）、`tests/test_studio_samples.py`（5）、`tests/test_studio_m2_api.py`（7）；更新 `tests/test_studio_store.py`、`tests/test_contracts.py`、前端 4 个测试文件（201→213 条） |

**M2 与设计的偏差/边界**：
1. 上传样本时长用 ffmpeg 归一后 WAV 帧数计算（未引入 ffprobe/mutagen）；MP3 上传依赖本机 ffmpeg。
2. LLM 标注逐批同步调用、无 usage/费用回传；未知角色自动创建上限 32 个/项目。
3. 批量任务仍为进程内内存态 + 单线程串行；取消在句间生效，当前句跑完。
4. 情绪/行内标签的听感改进未完成（仅标注与位置编辑）；P0 的「情绪可分辨 1/5、标签弱」仍需情绪化提示/样本与 ASR 复测。
