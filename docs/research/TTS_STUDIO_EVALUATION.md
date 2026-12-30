# 语音合成编辑器（剧本配音工作台）方案调研与评估

> 范围：在 xMOD-AAE 现有 TTS 链路上，增加「像 Vocaloid 一样控制一句话的音色/音调/情绪」+「给一段剧情文本分配多个角色合成」的创作编辑器。
> 性质：只读调研 + 方案评估，未改任何代码/契约/库。
> 日期：2026-12-28。实机环境：Windows，NVIDIA RTX 4090 / 24 GB（`nvidia-smi` 实测），Python 3.11。
> **后续定稿**：用户已拍板（纯云端 MiMo / 独立项目 / 句级半音偏移 / P0 与 P6-03 合并），完整解决方案见 [`../design/TTS_STUDIO_SOLUTION.md`](../design/TTS_STUDIO_SOLUTION.md)。本文保留为选型证据与对比。

## 0. 结论先行

1. **产品定位应该是「句级剧本配音编辑器」，不是 Vocaloid 克隆。** Vocaloid/歌声合成以「音符 + 歌词」为输入，能对逐音节的 F0、力度、气声做确定性编辑；朗读 TTS 以「文本」为输入，大模型 TTS 同输入重渲染结果不保证一致。**逐句**控制音色、情绪、音高偏移、语速、停顿完全可做；**逐字音高曲线**需要另起歌声合成或 F0 后处理路线，建议不进 MVP。
2. **现有仓库已经具备一半地基**：角色/对白归属、场景情绪、角色音色映射、逐段合成、内容寻址缓存、前后端契约。缺的是「句级参数模型 + 生成历史/锁定 + 时间轴导出 + 编辑器页面」。
3. **推荐两级引擎架构**：
   - **默认/立即可用：MiMo TTS**（已在项目内）。其 API 原生支持自然语言风格指令 + 括号风格标签 + 行内 `[音频标签]`，粒度到句/词/字；音色有 voicedesign 与 voiceclone。改造成本最低。
   - **可选的高表现/离线引擎：IndexTTS-2.5（0.8B）**。支持 8 维情绪向量、情绪强度 `emo_alpha`、情绪文本/音频参考、时长因子 0.5–2.0、拼音发音控制、零样本音色克隆；RTF ≈ 0.2（4090 实测数据见其 README）。本机 4090 可直接跑。CosyVoice 3（0.5B）为同类候补。
4. **第一版要做的 5 件事**：句级切分与角色标注 → 每句检查器（角色/音色/情绪标签+强度/音高偏移/语速/停顿）→ 逐句试听与重新生成 + 生成历史 → 锁定 → 整段拼接导出（MP3/WAV + 时间轴/SRT）。
5. **必须先做 3 个 PoC**（决定主引擎）：① 同一角色 voicedesign 多次调用是否保持同一音色；② MiMo 指令/标签对情绪、语速、音高的可感控制与边界；③ IndexTTS-2.5 本机部署的显存/RTF/输出稳定性与模型许可确认。

## 1. 现状基线（xMOD-AAE）

| 已有资产 | 位置 | 对编辑器的作用 |
|---|---|---|
| 角色/对白归属、场景情绪（`scenes.emotional_context`） | `analysis_pipeline`、`storage` | 剧本自动分角色 + 默认情绪来源 |
| 角色 → 音色映射（`voice_id/driver/voice_params`） | `character_engine`、`services/character_voice_service.py` | 角色表与音色绑定可直接复用 |
| 人工归属/覆盖（`ManualOverrideService`） | `services/manual_overrides.py` | 手动改派角色不丢自动结果 |
| 统一驱动抽象 `TTSDriver.synthesize(text, voice, output_path, voice_params)` | `src/tts_engine/drivers/` | 参数从 `voice_params` 进，新参数不改接口 |
| 内容寻址缓存（键 = `v|driver|voice|params|text` 的 md5） | `src/tts_engine/cache_manager.py` | 改参数即换缓存键，天然支持「调到哪算到哪」 |
| Vue 3 + Pinia + FastAPI + 契约 | `web/`、`src/server` | 新页面按 `#/studio` 加，不影响现有四个页面 |
| 逐段/逐句切分 `segment_builder`、播放预载 | `src/tts_engine` | 句级合成分片可复用 |

缺口（需要新做）：

- **没有句级参数模型**：目前只有角色级音色，`segments` 表无 `tone` 列；`SpeakerAssignment.tone` 解析后未持久化（全仓仅 `analysis_pipeline/pipeline.py:699`、`models.py:129`、`analyzer.py:97/294` 出现）。
- **driver 没有暴露可控参数**：`EdgeTTSDriver.synthesize` 丢弃了 `voice_params`；`edge_tts.Communicate` 本身支持 `rate/volume/pitch`（已装 `edge_tts 7.3.1` 源码确认：三个参数写入 SSML `<prosody pitch=... rate=... volume=...>`）。
- **MiMo 驱动只用了 voicedesign 声线描述**：`mimo_driver.py` 中 voicedesign 把 `voice_description` 放在 `user` 消息，内置音色把 `user` 固定为「请朗读以下文本」——没有用上 MiMo 文档里的风格指令与标签能力。
- **没有生成历史、逐句重生成、锁定、时间轴、音频导出**（现有是阅读器流式播放）。
- 当前 `edge-tts` 无情绪/风格控制；MiMo 当前代码也无法传逐句情绪。

实机/外部事实核对：

- 本机 GPU：RTX 4090，24564 MiB，驱动 616.56 —— 本地 0.5B–1.5B 级 TTS 模型可行。
- MiMo 模型页（更新于 2026-10-19）仍列 `mimo-v2.5-tts` / `mimo-v2.5-tts-voiceclone` / `mimo-v2.5-tts-voicedesign`；下线的是 `mimo-v2.5-pro`/`mimo-v2.5` 文本模型，**不影响当前 TTS 驱动**。
- 仓库处于 P0–P6 完成状态，直接给编辑器让路（不依赖 P6 未验证项）。

## 2. 关键认知：Vocaloid 与朗读 TTS 的差别

| 维度 | Vocaloid / 歌声合成（Synthesizer V、ACE Studio、DiffSinger） | 朗读 TTS（MiMo、IndexTTS、CosyVoice、Edge 等） |
|---|---|---|
| 输入单位 | 音符（音高+时长）+ 歌词 + 音素 | 文本（可加标签/指令/参考音频） |
| 音高控制 | 逐音节 F0 曲线、颤音、滑音 | 多为句级「偏移/语调描述」，精确 F0 曲线需要后处理或专门条件模型 |
| 参数编辑 | Pitch Deviation、Loudness、Tension、Breathiness、Voicing、Gender、Vocal Mode 等时间曲线（SynthV 脚本文档） | 情绪标签/指令/情感向量+强度、语速、音量、停顿；粒度取决于引擎 |
| 确定性 | 同输入可重合成，改参数只影响对应段 | 采样有随机性，同参数多次生成结果不同（ElevenLabs 文档亦明示） |
| 编辑形态 | 钢琴卷帘 + 参数 lane | 剧本/段落列表 + 逐句检查器 + 生成历史（ElevenLabs Studio 范式） |

**判断**：

- 「一句话的音色、音调、情绪」在 TTS 语境下应落为 **句级参数**：`voice`（音色）、`pitch`（半音偏移）与 `rate`（语速）、`emotion`（标签+强度+可选自由文本）——这三类都有成熟引擎路径。
- 「逐字音高曲线」若硬做，只有三条路：① 改用歌声合成引擎（本质变产品，且要音符/音素对齐）；② 对 TTS 输出用 WORLD/pyworld 等改 F0 曲线后重合成（保时长，但自然度退化，只宜小幅 ±2 半音）；③ 训练/选用带 F0 条件的模型（超大工程）。**全部不适合作为第一版功能。**

## 3. 引擎能力调研

### 3.1 现成可用（项目内）

| 能力 | Edge TTS（现用） | MiMo TTS（现用，需 API key） |
|---|---|---|
| 音色 | 内置多中文音色（`voice_registry.py`） | 预置音色（冰糖/茉莉/苏打/白桦 + 英文音色 + default）；`voicedesign` 文本描述设计；`voiceclone` 音频样本克隆 |
| 情绪 | **无** | `user` 消息写自然语言指令（含「导演模式」：角色/场景/指导、复合情绪）；`assistant` 文本开头加 `(风格)`（开心/悲伤/愤怒/温柔/慵懒/方言/唱歌 等，支持自定义）；正文任意位置插 `[音频标签]`（叹气/颤抖/气声/哽咽/停顿/语速加快 等） |
| 音高 | `Communicate(pitch=...)` 写进 SSML `<prosody>`；具体单位支持以服务端实测为准 | 只能靠自然语言指令近似（「语调上扬」「声音高亢」），**无显式数值参数** |
| 语速 | `rate=`（SSML） | 自然语言指令控制（「语速稍快」） |
| 粒度 | 句级（每次调用一次 prosody） | 段落/句/词/字（文档声称，需听测） |
| 成本/依赖 | 免费在线服务，质量/可用性不可控 | 云端 API，按量计费，有 RPM/TPM 限流 |
| 接入改动 | 驱动透传 `rate/pitch/volume` 即可 | 驱动把每句风格指令拼进 `user` 消息、标签拼进 `assistant` 文本；用 `voice_params` 传 |

> MiMo 文档：https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5
> MiMo 模型列表：https://mimo.mi.com/docs/zh-CN/quick-start/summary/model
> edge-tts SSML 生成：`.venv/Lib/site-packages/edge_tts/communicate.py`（`mkssml`）

### 3.2 云 API 备选

| 引擎 | 可控能力 | 备注 |
|---|---|---|
| **Azure Speech**（SSML） | `prosody pitch`（Hz/st/%）+ `contour`（句内多个时间点的音高曲线）+ `rate`/`volume`；`mstts:express-as` 的 `style`（sad/angry/cheerful/whispering/…）+ `styledegree`(0.01–2) + `role`；`break`、`emphasis` | **数值参数最标准**、有真「句级 contour」；但需要 Azure key，中文音色对 style/role 的支持面要逐一查 voice list。文档更新至 2026-12-07 |
| **Seed TTS 3.0**（字节，火山） | 媒体口径：80+ 情感标签、1000+ 音色 | 国内云，商用需账号/费用；未在本轮验证 |
| **Qwen-Audio-3.1 TTS / Fish Audio S2 Pro / ElevenLabs v4** 等 | 指令/标签/情感 + 克隆；ElevenLabs 有 Studio 全套剧本编辑产品 | 外部付费服务；外发数据需用户确认 |

> Azure SSML 文档：https://docs.azure.cn/zh-cn/ai-services/speech-service/speech-synthesis-markup-voice
> Seed TTS 3.0 报道：https://www.ithome.com/1/035/618.htm
> ElevenLabs Studio：https://elevenlabs.io/docs/eleven-creative/products/studio

### 3.3 本地开源模型（本机 4090 可行）

| 模型 | 可控参数 | 许可/部署 | 备注 |
|---|---|---|---|
| **IndexTTS-2.5**（B 站，0.8B） | 音色：零样本克隆（参考音频）；情绪：8 维情感向量 `[happy, angry, sad, afraid, disgusted, melancholic, surprised, calm]`、`emo_audio_prompt`、`emo_alpha`(0–1)、`emo_text` 文本情绪描述（`use_emo_text`/`use_qwen_emo`）；时长：`duration_factor` 0.5–2.0；发音：拼音/CMU/假名覆盖面替换；语言：中英日西阿 | `uv sync`；Windows 可用（DeepSpeed 可选）；CUDA 12.8+；README 实测 4090 RTF 0.20（2.5 bf16，整体）；**bilibili Model Use License**，商用需联系 | 与需求契合度最高：情绪强度 + 音色解耦 + 语速 + 拼音。**无显式 `pitch` 参数** |
| **CosyVoice 3**（阿里，0.5B/1.5B） | 指令控制（语言/方言/情绪/语速/音量/角色）；细粒度标签 `[laughter]`/`[breath]`/`<strong>xxx</strong>`；零样本克隆；流式 150ms | 仓库代码 Apache-2.0；模型权重另需确认；需 GPU | 指令语义丰富；有 18 方言；可用于「多角色 + 情绪」 |
| **VoxCPM2**（2B）、**Qwen3-TTS**(1.7B)、**Moss-TTS 1.5**、**FireRedTTS-2**、**OmniVoice**、**Fish S2** 等 | 均进入 2026 年开源 TTS 第一梯队（见 IndexTTS README 基准表） | 各自许可 | 作为备选池，不逐一展开 |
| **EmotiVoice**（网易，2023） | 情绪 prompt + 2000+ 音色，Apache-2.0 | 偏旧、依赖麻烦 | 不再优先 |

> IndexTTS README：https://github.com/index-tts/index-tts （IndexTTS-2.5 发布 2026-08-10）
> IndexTTS2 论文：https://ojs.aaai.org/index.php/AAAI/article/view/40820
> CosyVoice：https://github.com/FunAudioLLM/CosyVoice （`LICENSE` = Apache-2.0），论文 https://arxiv.org/html/2505.17589v2

**共同缺口**：本地模型和 MiMo 一样，**没有 Vocaloid 式的逐字 F0/张力/气声曲线编辑**；情绪控制是概率性的、需要听测与重 roll。ACE Studio（商用歌声）的「动态包络 + 气声/假声/张力/力度 + 自动/手动参数 + 用户参数锁定」是交互范本，但它面向唱歌。

## 4. 方案对比与推荐

| 路线 | 做什么 | 优点 | 代价/风险 |
|---|---|---|---|
| **A. 云 API 指令层（先做）** | 复用 MiMo 已有通路，扩 `voice_params`（情绪标签+强度、语速、音高近似、标签），句级参数经 driver 映射；Azure SSML 作为可选第二驱动提供数值 pitch/contour/express-as | 改动最小、无新依赖、现有项目即可跑通 | MiMo 无显式 pitch、voicedesign 音色一致性待验证、随机性、计费/限流 |
| **B. 本机开源引擎（并行评估）** | 起一个独立模型服务（IndexTTS-2.5/CosyVoice3），driver 走 HTTP；参考音频做角色音色，情感向量/文本+强度做情绪，duration_factor 做语速 | 离线、无调用费、情绪强度可控、音色跨句天然一致（同参考音频） | 显存常驻、模型下载/环境、首字延迟、许可确认、需要单独评测 |
| **C. 歌声合成/F0 后处理（远期可选）** | DiffSinger 或 pyworld 后处理改 F0 曲线 | 才可能逐字改音高曲线 | 产品性质变化、自然度/稳定性风险、维护成本高 |

**推荐**：**A 先行，B 作为 Trial，C 后置**。把参数语义与引擎解耦（见 §6 能力矩阵），使引擎可替换：M1 仅接 MiMo（+ Edge 基线），PoC 后用 IndexTTS-2.5 替换/并列，UI 自动按引擎能力置灰不支持的参数。

## 5. 产品方案：句级剧本配音工作台

### 5.1 交互范式（参考成熟产品）

- **ElevenLabs Studio（音频项目）**：导入文档/剧本 → 章节与段落列表 → 段落级分配 voice/model/override → 生成/重新生成（未改文本且未改音色时最多两次免费重生成）→ **逐段生成历史**（可试听/恢复/删除）→ **锁定段落** → **时间轴**（可拖动/裁剪/切分/复制片段）→ 插入停顿（break）→ 导出 MP3/WAV；同一段落内可按选区给不同 voice（多角色）。
- **ACE Studio（参数编辑）**：AI 自动生成参数 + 用户手绘保存为「用户参数」，自动部分可随歌词重算而用户参数锁定；动态包络 + 气声/假声/张力/力度。
- **MiMo（指令侧）**：可在 `user` 里给「角色/场景/指导」导演式指令，在 `assistant` 文本里插 `(风格)` 与 `[标签]`。

### 5.2 页面结构（新增 `#/studio`，不动现有阅读器）

```
┌ 顶部：项目名 · 保存状态 · 播放全部 · 导出(MP3/WAV + SRT/JSON) ┐
├───────────────┬─────────────────────────────┬───────────────┤
│ 角色表        │ 剧本区（按段落/句）          │ 检查器        │
│ 角色 A 语音···│ ● 旁白   雨夜……            │ 角色 [下拉]   │
│ 角色 B 语音···│ [角色A]  “你来了。”  ✔生成 │ 音色 [下拉+试听]│
│ + 新建角色    │ [角色B]  “嗯。”      ○未生成 │ 情绪 [标签+强度]│
│               │     + 插入句/停顿            │ 音高 [-12..+12st]│
│               ├─────────────────────────────┤ 语速 [-50..+50%]│
│               │ 时间轴（片段条 + 波形）       │ 音量 / 停顿     │
│               │                              │ 标签 [插入]     │
│               │                              │ 生成历史 (takes)│
│               │                              │ [🔒锁定] [↻重生成]│
└───────────────┴─────────────────────────────┴───────────────┘
```

- 文本区按「句」为最小单位（可合并/拆分），每句带角色色标与生成状态；时间轴由各句时长拼出（先不做钢琴卷帘）。
- **自动 + 手动**：新建项目时 AI 自动分角色/标情绪（复用分析管线，或对纯剧本走一个轻量 LLM 标注）；用户修改后可锁定（锁定后重新切分/自动重标不覆盖）。
- **默认不做**：钢琴卷帘、音符、逐字 F0 曲线、伴奏/混音多轨、视频。

### 5.3 MVP 验收标准（建议）

1. 粘贴一段含 2+ 角色的剧情文本，能一键切句并给出角色建议，人工可改派。
2. 每句可设：角色/音色、情绪（标签+强度，或自由文本指令）、音高偏移、语速、句前/句后停顿；本机驱动不支持项按能力矩阵灰显/降级。
3. 每句可单独试听与「重新生成」；同句多次生成保留历史可选回；生成后自动缓存（改参数才重合成）。
4. 锁定句不被重生成/整段覆盖；整段可播放、可导出 MP3 + 时间轴 JSON/SRT。
5. 现有 pytest / vitest / 契约检查全绿，阅读器功能零回归。

## 6. 数据与架构设计（落到 xMOD-AAE）

### 6.1 领域模型（独立于阅读器，建议新增表，schema 12）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `studio_projects` | `id, title, source_type(book/script), book_id, created_at, updated_at, settings_json` | 可独立，也可从书/章导入 |
| `studio_roles` | `id, project_id, name, color, driver, voice_id, voice_params_json, locked` | 角色与音色；可从书角色复制 |
| `studio_lines` | `id, project_id, idx, text, role_id, params_json, locked, state(pending/ok/stale/failed), duration_ms, order_key` | 一句一行（最小编辑单位，可合并/拆分） |
| `studio_takes` | `id, line_id, cache_key, path, params_json, created_at, selected` | 生成历史；同参数命中缓存不重复生成 |
| `studio_exports` | `id, project_id, format, path, timeline_json, created_at` | 导出记录 |

参数模型（`params_json`，进 `voice_params` 即进缓存键）：

| 字段 | 值域/语义 | MiMo 映射 | Edge 映射 | IndexTTS-2.5 映射 | Azure 映射 |
|---|---|---|---|---|---|
| `role_id / voice_id / driver` | 角色与音色 | 预置音色/voicedesign/voiceclone | voice name | 参考音频 | voice name |
| `emotion.tags` | 标签列表（如 `["悲伤","压低"]`） | `user` 指令 + `(风格)` 标签 | 不支持 | 8 维向量 / `emo_text` | `mstts:express-as style` |
| `emotion.intensity` | 0–2（1 为默认） | 指令措辞 | — | `emo_alpha` 0–1 | `styledegree` 0.01–2 |
| `emotion.text` | 自由文本（导演式） | `user` 指令 | — | `emo_text` | — |
| `pitch` | 半音 -12..+12 / 句内 contour | 自然语言近似（"语调偏高"） | `prosody pitch` | **无**（仅整体参考音频影响） | `prosody pitch`/`contour` |
| `rate` | 倍数 0.5–2.0 | 指令 | `prosody rate` | `duration_factor` 0.5–2.0 | `prosody rate` |
| `volume` | dB | 指令 | `prosody volume` | 后处理增益 | `prosody volume` |
| `pause_before/after` | ms | 拼接静音 | 拼接静音 | 拼接静音 | `<break>` 或拼接 |
| `inline_tags` | 行内事件（笑/叹气/停顿） | 文本内 `[音频标签]` | — | 文本/向量近似 | 文本/pauses |
| `pronunciation` | 词 → 拼音/音素 | `[标注]`?（以文档为准） | 不支持 | 拼音覆盖 | `<phoneme>` |

**能力矩阵**：每个 driver 声明 `capabilities: {emotion_tags, emotion_intensity, emotion_text, pitch, pitch_curve, rate, volume, pause, inline_tags, pronunciation, clone}`；UI 依此置灰/解释「该引擎以近似方式支持」；渲染层对不支持项做降级并记 `applied_params`，避免静默失败。

### 6.2 渲染与导出管线

```
line(params) ──► 参数归一化 ──► driver.synthesize(text, voice, voice_params) ──► CacheManager(key 含 params)
     │                                                                              │
     └────────► 缓存命中直接取 ──────────────────────────────────────────────────────┘
                                                                                    ▼
         拼接：句首尾静音 trim → 句间 pause → 响度归一化 → 整段混音 ──► MP3/WAV + timeline.json/SRT
```

- 现有 `CacheManager.get_cache_key` 已含 `voice_params` JSON（`src/tts_engine/cache_manager.py`），**参数改动自动生成新键**；编辑器无需另造缓存。
- 注意：`speed` 不参与缓存键（纯浏览器变速设计）；编辑器的语速若是合成侧真实参数，必须放进 `voice_params`（如 `rate`），不要复用播放器 `speed`。
- MiMo 风格标签与行内标签若直接改写文本，文本变化也会进入缓存键；但建议保留原文本，标签进 `params_json`，由 driver 渲染请求时拼接，便于回退与审计。
- 拼接层可用 ffmpeg（项目已有 `audio_converter`/`ffmpeg_path` 设置）；句间静音用拼接而非 `break`，避免引擎差异。

### 6.3 多角色分配

- **从书出发**：复用 `analysis_pipeline` 的说话人归属 + `segments.speaker_id` + `characters` 音色 + `scenes.emotional_context` 作为初始情绪；把 `SpeakerAssignment.tone` 落库（迁移新增列或写 `segments` 扩展表）后可直接作为默认情绪标签。
- **从纯文本出发**：一个轻量 LLM 标注入参（角色名/别名/情绪/句间停顿），输出同一 `studio_lines` 结构；人工覆盖走与 `ManualOverrideService` 相同的「人工优先」语义。
- **角色音色一致性**：若 MiMo `voicedesign` 逐句调用音色漂移，需把角色音色固化为一次生成样本后改走 `voiceclone`（PoC ①）。本地 IndexTTS / CosyVoice 用同一参考音频，天然一致。

### 6.4 API 草案（新增 router，契约版本 +1）

| 方法/路径 | 用途 |
|---|---|
| `POST /api/studio/projects` | 新建项目（`source`: `script` 文本 或 `book` + 章节范围） |
| `GET /api/studio/projects/{id}` | 项目 + 角色 + 行列表（含状态/时长） |
| `PUT /api/studio/projects/{id}/roles/{rid}` | 角色音色/参数 |
| `POST /api/studio/projects/{id}/split` | 自动切句 + 角色/情绪建议（可给 LLM 模式） |
| `PUT /api/studio/lines/{lid}` | 改文本/角色/参数/锁定 |
| `POST /api/studio/lines/{lid}/render` | 单句合成（返回 take/缓存键/时长） |
| `GET /api/studio/lines/{lid}/takes` | 生成历史；`POST .../takes/{tid}/select` 选回 |
| `POST /api/studio/projects/{id}/render` | 批量合成（未生成/过期），SSE 进度 |
| `POST /api/studio/projects/{id}/export` | 导出 MP3/WAV + 时间轴 JSON/SRT |
| `POST /api/studio/voices/preview` | 句级参数试听（复用现有音色试听思路） |

### 6.5 前端

- `web/src/views/StudioPage.vue` + `app/navigation.ts` 增加 `studio` 视图（hash `#/studio`，不引入 vue-router）；`NAV_ITEMS` 加「配音」。
- 语音试听/整段播放复用 `web/src/audio/engine.ts`（HTMLAudioElement + blob/URL），时间轴由 `duration_ms` 累加。
- 句编辑列表用虚拟滚动（长剧本）；检查器为受控表单；状态机：`pending → rendering → ok / failed → stale(参数已变)`。

## 7. 分阶段推进（按依赖与验收，不给工期承诺）

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| **P0 选型 PoC** | ① MiMo：同一句同参数重生成 5 次，比较音色一致性（voicedesign vs voiceclone）；② MiMo：情绪/语速/音高指令的可感度与边界（盲听打分）；③ IndexTTS-2.5 本机装通：显存/RTF/中文情绪向量效果/声音相似度；④ 许可确认 | 四项都有可复现的数字/听测记录；确定默认引擎与角色音色固化方式 |
| **M1 句级编辑器 MVP** | 新表迁移（schema 12）、`studio` API、`#/studio` 页面、句级参数（角色/情绪/音高/语速/停顿）、单句试听/重生成、缓存接入、整段导出 | §5.3 验收 1–5 全过；现有测试全绿 |
| **M2 多角色剧本** | 书/纯文本导入与自动切句分角、情绪预标注（含 `tone` 落库）、生成历史/锁定、时间轴与 SRT、批量渲染进度（SSE） | 一段 2+ 角色剧情从粘贴到导出全程可走；人工覆盖不丢 |
| **M3 细粒度** | 词级标签/停顿/重音、发音词典（MiMo/IndexTTS 拼音）、按引擎能力的参数矩阵 UI；IndexTTS-2.5 若 PoC 通过则作为第二驱动接入 | 能力矩阵驱动 UI；参数改动缓存命中/失效可验证 |
| **M4 可选：音高曲线** | 评估 Azure SSML contour 或 pyworld 后处理；结论写入报告，未证明收益不进默认 | 有对照评测与回退开关 |

## 8. 风险与待决

| 风险 | 说明 | 应对 |
|---|---|---|
| 非确定性 | 同参数重生成结果不同（ElevenLabs 文档明示；MiMo/IndexTTS 同理） | 生成历史 + 重 roll + 锁定；不要承诺「参数=唯一结果」 |
| 角色跨句音色漂移 | MiMo voicedesign 每次按描述生成；分句调用可能音色不一 | PoC ① 验证；不稳则角色走 voiceclone/固定参考音频 |
| 情绪控制不可量化 | 标签/指令是概率性引导；跨引擎语义不对齐 | 统一内部标签→各引擎映射表；听测校准；UI 标注「近似」 |
| 「音调」精确控制缺失 | MiMo/IndexTTS 无显式 pitch 参数 | 句级 pitch 用 Edge/Azure 或 IndexTTS 后处理/参考音频；能力矩阵如实标注 |
| 成本与限流 | MiMo 按量、RPM/TPM；长剧本成本累积 | 句级缓存复用；批量前预估；本地引擎作离线主力的可能性 |
| 本地模型工程 | 显存常驻、模型下载、CUDA 12.8、Windows 兼容 | 独立本地服务进程 + HTTP driver；不污染主应用 venv |
| 许可 | IndexTTS：bilibili Model Use License（商用需联系）；CosyVoice：代码 Apache-2.0，权重条款另确认；MiMo：平台条款 | 商用前逐项确认；不把未确认模型设为默认 |
| 范围膨胀 | 变成 DAW/歌声编辑器 | 明确 M1–M2 不做音符/钢琴卷帘/混音多轨 |

**需要用户拍板的**：

1. 默认引擎是坚持纯云端（MiMo，零本地模型运维）还是接受本机 4090 常驻一个模型服务（IndexTTS-2.5 / CosyVoice 3，离线且情绪/语速可控）？
2. 编辑器是**独立项目**（粘贴任意剧本）还是**挂到现有书上**（复用角色/分析）？两者皆可，但数据模型与入口先做一个。
3. 「音调」接受到什么程度：句级半音偏移即可，还是一定要句内音高曲线（后者要走 Azure contour 或歌声/后处理路线）？
4. 是否需要把 P6-03 未完成的真实模型对照与编辑器 PoC 合并做（听测需要强模型）？

## 9. 参考链接

- MiMo TTS 使用指南（风格/标签/音色设计/克隆）：https://mimo.mi.com/docs/zh-CN/quick-start/usage-guide/audio/speech-synthesis-v2.5
- MiMo 模型列表：https://mimo.mi.com/docs/zh-CN/quick-start/summary/model
- Azure SSML（prosody pitch/contour、express-as、break、role）：https://docs.azure.cn/zh-cn/ai-services/speech-service/speech-synthesis-markup-voice
- IndexTTS（IndexTTS-2.5 情感向量/时长/拼音/RTF）：https://github.com/index-tts/index-tts
- IndexTTS2 论文（AAAI）：https://ojs.aaai.org/index.php/AAAI/article/view/40820
- CosyVoice（Fun-CosyVoice3-0.5B-2512、Apache-2.0）：https://github.com/FunAudioLLM/CosyVoice
- CosyVoice3 论文：https://arxiv.org/html/2505.17589v2
- EmotiVoice：https://github.com/netease-youdao/EmotiVoice
- ElevenLabs Studio 文档（生成历史、锁定、时间轴、重生成、Actor Mode）：https://elevenlabs.io/docs/eleven-creative/products/studio
- ElevenLabs v3 Audio Tags：https://elevenlabs.io/blog/eleven-v3-audio-tags-bringing-multi-character-dialogue-to-life
- Synthesizer V 参数定义（Pitch Deviation/Loudness/Tension/Breathiness/Voicing/Gender/Vocal Mode）：https://resource.dreamtonics.com/scripting/Automation.html
- ACE Studio 人声参数（动态、气声/假声/张力/力度、自动/手动、用户参数）：https://docs.acestudio.ai/zh/ai-vocal-synth/creating-ai-vocals/vocal-parameters
- Seed TTS 3.0 报道：https://www.ithome.com/1/035/618.htm

### 本仓库内部依据

- 驱动接口与实现：`src/tts_engine/drivers/base.py`、`edge_tts_driver.py`、`mimo_driver.py`
- 缓存键：`src/tts_engine/cache_manager.py::get_cache_key`（`v|driver|voice|params|text`）
- 角色与音色：`src/services/character_voice_service.py`、`src/character_engine/voice_mapper.py`
- 分析输出（`tone` 未落库）：`src/analysis_pipeline/models.py:129`、`pipeline.py:699`、`analyzer.py:294`
- 前端导航（新增页面落点）：`web/src/app/navigation.ts`
