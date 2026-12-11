<script setup lang="ts">
// 设置页（P4-02）：首次配置 + 模型/语音/播放/缓存/高级。
//
// 关键语义（契约 §8）：
// - 只提交**变化过的键**（patch）；数值键按数字提交，非法值本地先拦；
// - 密钥三态：留空=保留、填写=设置、点「清除」=提交空串；保存成功后表单里的
//   明文立即清空，并回读服务端的遮蔽视图（Pinia 不留明文）；
// - 保存失败/部分被拒时**不显示成功**，逐键给出原因。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { describeError } from '../app/errors'
import type { ErrorInfo } from '../app/errors'
import { withToken } from '../api/client'
import type {
  CacheInfo,
  LlmTestResponse,
  RejectedSetting,
  VoiceInfo,
} from '../api/types'
import {
  buildSettingsPatch,
  changedSettingKeys,
  NUMBER_KEYS,
  SETTINGS_DEFAULTS,
  TEXT_KEYS,
  validateSettings,
} from '../app/settingsForm'
import type { PatchInput } from '../app/settingsForm'
import { MIMO_DEFAULT_VOICE, MIMO_DRIVER, voiceDescription, withVoiceDescription } from '../app/mimoVoice'
import StateView from '../components/StateView.vue'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'

const settings = useSettingsStore()
const ui = useUiStore()

const form = reactive<Record<string, string>>({ ...SETTINGS_DEFAULTS })
const baseline = reactive<Record<string, string>>({ ...SETTINGS_DEFAULTS })
const secretForm = reactive({ llm_api_key: '', mimo_api_key: '' })
const clearSecrets = reactive({ llm_api_key: false, mimo_api_key: false })
const voiceParamsText = ref('')

const loading = ref(true)
const loadError = ref<ErrorInfo | null>(null)
const saving = ref(false)
const testing = ref(false)
const testResult = ref<LlmTestResponse | null>(null)
const rejected = ref<RejectedSetting[]>([])
const cache = ref<CacheInfo | null>(null)
const cacheBusy = ref(false)
const previewing = ref(false)
const narratorVoices = ref<VoiceInfo[]>([])
const defaultNarratorVoice = ref('')
let previewEl: HTMLAudioElement | null = null

const narratorDriver = computed(() => form.narrator_driver || form.tts_driver || settings.currentDriver)
const narratorParams = computed<Record<string, unknown> | null | undefined>(() => {
  if (!voiceParamsText.value.trim()) return null
  try {
    const params: unknown = JSON.parse(voiceParamsText.value)
    if (params && typeof params === 'object' && !Array.isArray(params)) return params as Record<string, unknown>
  } catch {
    return undefined
  }
})
const narratorDescription = computed({
  get: () => voiceDescription(narratorParams.value),
  set: (description: string) => {
    if (narratorParams.value === undefined) return
    const params = description.length
      ? { ...narratorParams.value, voice_description: description }
      : withVoiceDescription(narratorParams.value, '')
    voiceParamsText.value = params ? JSON.stringify(params, null, 2) : ''
  },
})

const firstRun = computed(
  () => !settings.hasLlmKey && !settings.hasMimoKey && !settings.values.llm_endpoint,
)

function patchInput(): PatchInput {
  return {
    form,
    baseline,
    secrets: {
      llm_api_key: secretForm.llm_api_key,
      mimo_api_key: secretForm.mimo_api_key,
    },
    clear: {
      llm_api_key: clearSecrets.llm_api_key,
      mimo_api_key: clearSecrets.mimo_api_key,
    },
    voiceParamsText: voiceParamsText.value,
    baselineVoiceParams: baseline.narrator_voice_params ?? '',
  }
}

const changedKeys = computed(() => changedSettingKeys(patchInput()))

async function loadAll(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    await settings.load()
    resetFormFromStore()
    await loadNarratorVoices()
    cache.value = await settings.cacheInfo().catch(() => null)
  } catch (error) {
    loadError.value = describeError(error)
  } finally {
    loading.value = false
  }
}

function resetFormFromStore(): void {
  for (const key of [...TEXT_KEYS, ...NUMBER_KEYS]) {
    const value = settings.values[key]
    form[key] =
      value === undefined || value === null
        ? SETTINGS_DEFAULTS[key] ?? ''
        : value
    baseline[key] = form[key]
  }
  const rawParams = settings.values.narrator_voice_params
  let pretty = ''
  if (rawParams) {
    try {
      pretty = JSON.stringify(JSON.parse(rawParams), null, 2)
    } catch {
      pretty = rawParams
    }
  }
  voiceParamsText.value = pretty
  baseline.narrator_voice_params = pretty
  secretForm.llm_api_key = ''
  secretForm.mimo_api_key = ''
  clearSecrets.llm_api_key = false
  clearSecrets.mimo_api_key = false
  rejected.value = []
}

async function loadNarratorVoices(): Promise<void> {
  const driver = narratorDriver.value
  if (!driver) return
  try {
    const response = await settings.driverVoices(driver)
    if (narratorDriver.value !== driver) return
    narratorVoices.value = response.voices
    defaultNarratorVoice.value = response.defaultNarratorVoice
  } catch {
    if (narratorDriver.value !== driver) return
    narratorVoices.value = []
    defaultNarratorVoice.value = ''
  }
}

watch(narratorDriver, () => {
  if (!loading.value) void loadNarratorVoices()
})

function resetNarratorVoice(): void {
  form.narrator_voice = ''
  defaultNarratorVoice.value = ''
  narratorVoices.value = []
}

watch(
  () => settings.stale,
  (stale) => {
    // 服务端广播 settings_changed：页面在场时重读，避免显示过期值。
    if (stale && !loading.value && !saving.value) void loadAll()
  },
)

async function save(): Promise<void> {
  const problem = validateSettings(patchInput())
  if (problem) {
    ui.notify('warning', problem)
    return
  }
  const patch = buildSettingsPatch(patchInput())
  if (Object.keys(patch).length === 0) {
    ui.notify('info', '没有需要保存的修改')
    return
  }
  saving.value = true
  rejected.value = []
  try {
    const result = await settings.save(patch)
    rejected.value = result.rejected
    if (result.rejected.length > 0) {
      ui.notify(
        'warning',
        `部分设置未生效：${result.rejected.map((item) => item.key).join('、')}`,
      )
    } else {
      ui.notify('success', '设置已保存')
    }
    // 不论成功与否都不在表单里保留明文密钥。
    resetFormFromStore()
    cache.value = await settings.cacheInfo().catch(() => cache.value)
  } catch (error) {
    ui.reportError(error, '保存设置失败')
  } finally {
    saving.value = false
  }
}

async function testLlm(): Promise<void> {
  testing.value = true
  testResult.value = null
  try {
    testResult.value = await settings.testLlm({
      mode: form.llm_mode || undefined,
      endpoint: form.llm_endpoint || undefined,
      model: form.llm_model || undefined,
      apiKey: secretForm.llm_api_key || undefined,
    })
    ui.notify(
      testResult.value.ok ? 'success' : 'error',
      testResult.value.message,
    )
  } catch (error) {
    ui.reportError(error, '测试模型连接失败')
  } finally {
    testing.value = false
  }
}

async function refreshCache(): Promise<void> {
  cacheBusy.value = true
  try {
    cache.value = await settings.cacheInfo()
  } catch (error) {
    ui.reportError(error, '读取缓存信息失败')
  } finally {
    cacheBusy.value = false
  }
}

async function clearCache(): Promise<void> {
  cacheBusy.value = true
  try {
    const result = await settings.clearCache()
    ui.notify('success', `已清理 ${result.cleared} 个缓存文件`)
    cache.value = await settings.cacheInfo()
  } catch (error) {
    ui.reportError(error, '清理缓存失败')
  } finally {
    cacheBusy.value = false
  }
}

async function previewVoice(): Promise<void> {
  if (narratorParams.value === undefined) {
    ui.notify('warning', '请将旁白音色参数改为合法的 JSON 对象')
    return
  }
  const voiceId = form.narrator_voice || defaultNarratorVoice.value || (narratorDriver.value === MIMO_DRIVER ? MIMO_DEFAULT_VOICE : '')
  if (!voiceId) {
    ui.notify('warning', '请先选择旁白音色')
    return
  }
  previewing.value = true
  try {
    const result = await settings.previewVoice({
      text: '旁白音色试听：风声穿过长廊，灯影轻轻摇晃。',
      voiceId,
      driver: narratorDriver.value || undefined,
      voiceParams: narratorParams.value,
    })
    if (previewEl) previewEl.pause()
    previewEl = new Audio(withToken(result.url))
    await previewEl.play()
    ui.notify(
      'success',
      `试听已开始（${result.format}，${Math.round(result.durationMs)} ms${result.cached ? '，命中缓存' : ''}）`,
    )
  } catch (error) {
    ui.reportError(error, '试听失败')
  } finally {
    previewing.value = false
  }
}

onMounted(() => {
  void loadAll()
})
onBeforeUnmount(() => previewEl?.pause())
</script>

<template>
  <div class="settings-page">
    <header class="page-header">
      <h1>设置</h1>
      <div class="actions">
        <span v-if="changedKeys.length > 0" class="dirty">
          {{ changedKeys.length }} 项待保存
        </span>
        <button class="primary" type="button" :disabled="saving || loading" @click="save">
          {{ saving ? '保存中…' : '保存修改' }}
        </button>
      </div>
    </header>

    <StateView
      v-if="loading || loadError"
      :phase="loadError ? 'error' : 'loading'"
      :error="loadError"
      loading-text="正在读取设置…"
      @retry="loadAll"
    />
    <template v-else>
      <div v-if="firstRun" class="first-run">
        首次配置：选择模型模式 → 填写端点/模型（或使用本地 Ollama）→ 测试连接 →
        配置语音驱动与 🔊 旁白音色 → 保存。密钥只在保存时提交，页面上不会回显。
      </div>

      <section class="card">
        <h2>模型（LLM）</h2>
        <div class="row">
          <label for="llm-mode">模式</label>
          <select id="llm-mode" v-model="form.llm_mode">
            <option value="ollama">本地 Ollama</option>
            <option value="cloud">云端 OpenAI 兼容接口</option>
          </select>
          <span v-if="form.llm_mode === 'ollama'" class="hint">默认探测 http://localhost:11434</span>
        </div>
        <template v-if="form.llm_mode === 'cloud'">
          <div class="row">
            <label for="llm-endpoint">端点</label>
            <input
              id="llm-endpoint"
              v-model="form.llm_endpoint"
              placeholder="https://api.example.com/v1/chat/completions"
            />
          </div>
          <div class="row">
            <label for="llm-model">模型</label>
            <input id="llm-model" v-model="form.llm_model" placeholder="gpt-4o-mini" />
          </div>
        </template>
        <div class="row">
          <label for="llm-key">API 密钥</label>
          <input
            id="llm-key"
            v-model="secretForm.llm_api_key"
            type="password"
            autocomplete="off"
            :placeholder="settings.hasLlmKey ? '已设置（留空保留，填写则替换）' : '未设置'"
          />
          <label v-if="settings.hasLlmKey" class="inline">
            <input v-model="clearSecrets.llm_api_key" type="checkbox" />
            清除已保存密钥
          </label>
        </div>
        <div class="row">
          <button type="button" :disabled="testing" @click="testLlm">
            {{ testing ? '测试中…' : '测试连接' }}
          </button>
          <span v-if="testResult" class="test-result" :class="{ ok: testResult.ok }">
            {{ testResult.message }}
          </span>
        </div>
      </section>

      <section class="card">
        <h2>语音（TTS）</h2>
        <div class="row">
          <label for="tts-driver">TTS 驱动</label>
          <select id="tts-driver" v-model="form.tts_driver" @change="!form.narrator_driver && resetNarratorVoice()">
            <option v-for="driver in settings.drivers" :key="driver.id" :value="driver.id">
              {{ driver.id }}（{{ driver.voiceCount }} 个音色）
            </option>
          </select>
        </div>
        <div class="row">
          <label for="narrator-driver">旁白驱动</label>
          <select id="narrator-driver" v-model="form.narrator_driver" @change="resetNarratorVoice">
            <option value="">跟随 TTS 驱动</option>
            <option v-for="driver in settings.drivers" :key="driver.id" :value="driver.id">
              {{ driver.id }}
            </option>
          </select>
        </div>
        <div class="row">
          <label for="narrator-voice">旁白音色</label>
          <select id="narrator-voice" v-model="form.narrator_voice">
            <option value="">未选择（使用驱动默认）</option>
            <option v-if="form.narrator_voice && !narratorVoices.some((voice) => voice.name === form.narrator_voice)" :value="form.narrator_voice">
              {{ form.narrator_voice }}
            </option>
            <option v-for="voice in narratorVoices" :key="voice.name" :value="voice.name">
              {{ voice.name }}{{ voice.gender ? ` · ${voice.gender}` : '' }}
            </option>
          </select>
          <button type="button" :disabled="previewing" @click="previewVoice">
            {{ previewing ? '合成中…' : '试听' }}
          </button>
        </div>
        <div v-if="narratorDriver === MIMO_DRIVER" class="row column">
          <label for="narrator-description">MiMo 旁白音色描述</label>
          <textarea id="narrator-description" v-model="narratorDescription" rows="3"
            :disabled="narratorParams === undefined" aria-describedby="narrator-description-hint"
            placeholder="例如，声音沉稳清亮，语速适中，像在讲故事" />
          <span id="narrator-description-hint" class="hint">填写后使用 MiMo 音色设计；留空时使用所选预设或默认音色。</span>
        </div>
        <div class="row">
          <label for="mimo-key">MiMo 密钥</label>
          <input
            id="mimo-key"
            v-model="secretForm.mimo_api_key"
            type="password"
            autocomplete="off"
            :placeholder="settings.hasMimoKey ? '已设置（留空保留，填写则替换）' : '使用 MiMo 驱动时必填'"
          />
          <label v-if="settings.hasMimoKey" class="inline">
            <input v-model="clearSecrets.mimo_api_key" type="checkbox" />
            清除
          </label>
        </div>
        <div class="row column">
          <label for="narrator-params">旁白音色参数（JSON）</label>
          <textarea
            id="narrator-params"
            v-model="voiceParamsText"
            rows="3"
            placeholder='可选，例如 {"speed": 0.95}'
          />
        </div>
      </section>

      <section class="card">
        <h2>播放与分析</h2>
        <div class="row">
          <label for="default-speed">默认速度</label>
          <input id="default-speed" v-model="form.default_speed" type="number" min="0.25" max="3" step="0.05" />
          <span class="hint">0.25–3.0，只影响新起播</span>
        </div>
        <div class="row">
          <label for="budget">单请求预算（tokens）</label>
          <input id="budget" v-model="form.budget_tokens" type="number" min="1000" step="500" />
        </div>
        <div class="row">
          <label for="confidence">置信度阈值</label>
          <input id="confidence" v-model="form.confidence_threshold" type="number" min="0" max="1" step="0.05" />
        </div>
        <div class="row">
          <label for="chunk-target">目标切块字数</label>
          <input id="chunk-target" v-model="form.chunk_target_size" type="number" min="100" step="100" />
        </div>
        <div class="row">
          <label for="active-chars">活跃角色上限</label>
          <input id="active-chars" v-model="form.active_character_limit" type="number" min="1" step="1" />
        </div>
        <div class="row">
          <label for="reanalysis-convergence">重分析收敛</label>
          <select id="reanalysis-convergence" v-model="form.reanalysis_convergence">
            <option value="on">开启（下游输入未变就复用后文结果）</option>
            <option value="off">关闭（命中块之后全部重跑）</option>
          </select>
        </div>
      </section>

      <section class="card">
        <h2>缓存</h2>
        <div class="row">
          <label for="cache-limit">上限（MB）</label>
          <input id="cache-limit" v-model="form.cache_size_limit_mb" type="number" min="64" step="64" />
          <span class="hint">保存后立即生效</span>
        </div>
        <div class="row cache-row">
          <template v-if="cache">
            <span class="hint">
              {{ cache.files }} 个文件 · {{ cache.sizeMb.toFixed(1) }} MB / {{ cache.maxSizeMb }} MB
            </span>
            <span class="hint path">{{ cache.dir }}</span>
          </template>
          <span v-else class="hint">缓存信息不可用</span>
          <button type="button" :disabled="cacheBusy" @click="refreshCache">刷新</button>
          <button type="button" :disabled="cacheBusy" @click="clearCache">清空缓存</button>
        </div>
      </section>

      <section class="card">
        <h2>高级</h2>
        <div class="row">
          <label for="ffmpeg">ffmpeg 路径</label>
          <input id="ffmpeg" v-model="form.ffmpeg_path" placeholder="留空则使用 PATH 中的 ffmpeg" />
          <span class="hint">缺失时仍可播放，但部分格式转换不可用</span>
        </div>
      </section>

      <div v-if="rejected.length > 0" class="rejected">
        <div class="title">以下键未生效</div>
        <div v-for="item in rejected" :key="item.key" class="item">
          <code>{{ item.key }}</code> · {{ item.code }} · {{ item.message }}
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.settings-page {
  max-width: 960px;
  margin: 0 auto;
  padding: 22px clamp(12px, 3vw, 26px) 48px;
}
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}
h1 {
  font-size: 20px;
  margin: 0;
}
.actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.dirty {
  font-size: 12px;
  color: var(--warning);
}
.first-run {
  border: 1px solid rgba(24, 160, 88, 0.45);
  background: rgba(24, 160, 88, 0.08);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.7;
  margin-bottom: 14px;
}
.card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 14px;
  background: var(--surface);
}
.card h2 {
  font-size: 15px;
  margin: 0 0 10px;
}
.row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}
.row.column {
  flex-direction: column;
  align-items: stretch;
}
.row label {
  min-width: 130px;
  font-size: 13px;
  color: var(--muted);
  flex: none;
}
.row input,
.row select,
.row textarea {
  padding: 5px 8px;
  font-size: 13px;
  width: min(100%, 340px);
  min-width: 0;
  box-sizing: border-box;
}
.row input[type='checkbox'] {
  min-width: auto;
  width: auto;
}
.row label.inline {
  width: auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--danger);
}
.row.column textarea { width: 100%; resize: vertical; }
.hint {
  font-size: 12px;
  color: var(--muted);
}
.hint.path {
  max-width: min(100%, 420px);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.test-result {
  font-size: 12px;
  color: #d03050;
}
.test-result.ok {
  color: #18a058;
}
.primary {
  font-weight: 600;
  padding: 6px 16px;
  cursor: pointer;
}
.rejected {
  border: 1px solid rgba(208, 48, 80, 0.4);
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
  color: #d03050;
}
.rejected .title {
  font-weight: 600;
  margin-bottom: 6px;
}
.rejected code {
  font-family: Consolas, monospace;
}
</style>
