<script setup lang="ts">
// 角色编辑（P4-06）：改名 + 选择驱动/音色 + 试听。
//
// 试听走 /api/audio/preview（P3-09）：不装载正文、不认领播放控制、不改进度。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { withToken } from '../api/client'
import type { Character, DriverSummary, VoiceInfo } from '../api/types'
import { MIMO_DEFAULT_VOICE, MIMO_DRIVER, voiceDescription, withVoiceDescription } from '../app/mimoVoice'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'

const props = defineProps<{
  character: Character
  drivers: DriverSummary[]
  currentDriver: string
}>()
const emit = defineEmits<{
  (e: 'save', payload: { name: string; driver: string; voiceId: string; voiceParams?: Record<string, unknown> | null }): void
  (e: 'cancel'): void
}>()

const settings = useSettingsStore()
const ui = useUiStore()

const name = ref(props.character.name)
const driver = ref(props.character.driver || props.currentDriver)
const voiceId = ref(props.character.voice_id || '')
const initialDriver = driver.value
const description = ref(voiceDescription(props.character.voice_params))
const designed = computed(() => driver.value === MIMO_DRIVER && !!description.value.trim())
const selectedVoice = computed(() => voiceId.value.trim() || (designed.value ? MIMO_DEFAULT_VOICE : ''))
const voiceParams = computed(() => {
  const previous = driver.value === initialDriver ? props.character.voice_params ?? null : null
  return driver.value === MIMO_DRIVER ? withVoiceDescription(previous, description.value) : previous
})
const voices = ref<VoiceInfo[]>([])
const loadingVoices = ref(false)
const previewing = ref(false)
const nameError = ref('')
let previewEl: HTMLAudioElement | null = null

async function loadVoices(): Promise<void> {
  const target = driver.value
  if (!target) return
  loadingVoices.value = true
  try {
    const response = await settings.driverVoices(target)
    if (driver.value !== target) return
    voices.value = response.voices
    if (!voiceId.value && response.defaultNarratorVoice) {
      voiceId.value = response.defaultNarratorVoice
    }
  } catch (error) {
    if (driver.value !== target) return
    voices.value = []
    ui.reportError(error, '读取音色失败')
  } finally {
    if (driver.value === target) loadingVoices.value = false
  }
}

function changeDriver(): void {
  voices.value = []
  voiceId.value = driver.value === initialDriver ? props.character.voice_id : ''
  void loadVoices()
}

async function preview(): Promise<void> {
  if (!selectedVoice.value) {
    ui.notify('warning', '请先选择音色')
    return
  }
  previewing.value = true
  try {
    const result = await settings.previewVoice({
      text: `这是${name.value.trim() || '角色'}的试听。`,
      voiceId: selectedVoice.value,
      driver: driver.value || undefined,
      ...(voiceParams.value ? { voiceParams: voiceParams.value } : {}),
    })
    if (previewEl) previewEl.pause()
    previewEl = new Audio(withToken(result.url))
    await previewEl.play()
    ui.notify('success', `试听已开始（${result.format}${result.cached ? '，命中缓存' : ''}）`)
  } catch (error) {
    ui.reportError(error, '试听失败')
  } finally {
    previewing.value = false
  }
}

function save(): void {
  const trimmed = name.value.trim()
  if (!trimmed) {
    nameError.value = '角色名不能为空'
    return
  }
  nameError.value = ''
  emit('save', {
    name: trimmed,
    driver: driver.value,
    voiceId: selectedVoice.value,
    ...(voiceParams.value || props.character.voice_params ? { voiceParams: voiceParams.value } : {}),
  })
}

onMounted(() => {
  void loadVoices()
})
onBeforeUnmount(() => {
  previewEl?.pause()
})
</script>

<template>
  <div class="overlay" @click.self="emit('cancel')">
    <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="edit-character-title" @keydown.esc="emit('cancel')">
      <div class="title" id="edit-character-title">编辑角色</div>
      <div class="row">
        <label for="char-name">角色名</label>
        <input id="char-name" v-model="name" @keyup.enter="save" />
      </div>
      <div v-if="nameError" class="error">{{ nameError }}</div>
      <div class="row">
        <label for="char-driver">驱动</label>
        <select id="char-driver" v-model="driver" @change="changeDriver">
          <option v-for="item in drivers" :key="item.id" :value="item.id">
            {{ item.id }}
          </option>
        </select>
      </div>
      <div class="row">
        <label for="char-voice">{{ driver === MIMO_DRIVER ? '预设音色' : '音色' }}</label>
        <select id="char-voice" v-model="voiceId">
          <option value="">未选择</option>
          <option v-if="voiceId && !voices.some((voice) => voice.name === voiceId)" :value="voiceId">{{ voiceId }}</option>
          <option v-for="voice in voices" :key="voice.name" :value="voice.name">
            {{ voice.name }}{{ voice.gender ? ` · ${voice.gender}` : '' }}
          </option>
        </select>
      </div>
      <div v-if="driver === MIMO_DRIVER" class="prompt-field">
        <label for="char-voice-description">音色描述</label>
        <textarea id="char-voice-description" v-model="description" rows="3"
          aria-describedby="char-voice-hint" placeholder="例如，音色低沉温和，语速偏慢，带轻微气声" />
        <span id="char-voice-hint" class="hint">填写后使用 MiMo 音色设计；留空时使用预设音色。</span>
      </div>
      <div class="row">
        <button type="button" :disabled="previewing || loadingVoices" @click="preview">
          {{ previewing ? '合成中…' : '试听' }}
        </button>
        <span class="hint">试听不进入正文队列，不改阅读进度</span>
      </div>
      <div class="actions">
        <button class="primary" type="button" :disabled="loadingVoices" @click="save">保存</button>
        <button type="button" @click="emit('cancel')">取消</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.3);
  z-index: 1000;
  display: grid;
  place-items: center;
}
.dialog {
  width: min(440px, calc(100% - 24px));
  max-height: calc(100dvh - 24px);
  overflow-y: auto;
  background: var(--surface);
  color: var(--text);
  border-radius: 8px;
  padding: 14px;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.25);
}
.title {
  font-weight: 700;
  margin-bottom: 10px;
}
.row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.row label {
  width: 64px;
  font-size: 13px;
  color: var(--muted);
}
.row input,
.row select {
  flex: 1;
  min-width: 0;
  padding: 4px 8px;
  font-size: 13px;
}
.prompt-field { display: grid; gap: 5px; margin-bottom: 12px; font-size: 13px; }
.prompt-field textarea { width: 100%; padding: 7px 8px; resize: vertical; }
.error {
  color: var(--danger);
  font-size: 12px;
  margin: -4px 0 8px 66px;
}
.hint {
  font-size: 12px;
  color: var(--muted);
}
.actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}
.actions button {
  cursor: pointer;
}
.primary {
  font-weight: 600;
}
</style>
