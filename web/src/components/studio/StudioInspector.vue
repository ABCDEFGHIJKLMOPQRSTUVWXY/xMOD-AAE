<script setup lang="ts">
// 句级检查器：角色/文本/情绪/音高/语速/音量/停顿/行内标签 + 生成历史。
import { computed, ref, watch } from 'vue'
import type {
  StudioEmotionTagGroup,
  StudioLine,
  StudioLineParams,
  StudioRole,
  StudioTake,
} from '../../api/types'
import {
  QUICK_INLINE_TAGS,
  STUDIO_PAUSE_MAX_MS,
  STUDIO_PITCH_STEP,
  STUDIO_PITCH_UI_MAX,
  STUDIO_PITCH_UI_MIN,
  STUDIO_RATE_MAX,
  STUDIO_RATE_MODE_OPTIONS,
  STUDIO_RATE_MIN,
  STUDIO_VOLUME_MAX,
  STUDIO_VOLUME_MIN,
  addInlineTag,
  clampNumber,
  fullParams,
  removeInlineTag,
  toggleEmotionTag,
} from '../../app/studioParams'
import type { FullStudioParams, StudioRateMode } from '../../app/studioParams'

const props = defineProps<{
  line: StudioLine
  roles: StudioRole[]
  emotionGroups: StudioEmotionTagGroup[]
  takes: StudioTake[]
  busy: boolean
  saving: boolean
  saveError: string | null
}>()

const emit = defineEmits<{
  (e: 'text', lineId: string, text: string): void
  (e: 'role', lineId: string, roleId: string): void
  (e: 'params', lineId: string, params: StudioLineParams): void
  (e: 'audition'): void
  (e: 'regenerate'): void
  (e: 'lock'): void
  (e: 'play', url: string): void
  (e: 'select-take', takeId: string): void
  (e: 'delete-take', takeId: string): void
}>()

const draft = ref<FullStudioParams>(fullParams(props.line.params))
const textDraft = ref(props.line.text)
const inlineTagText = ref('')
const inlineTagAt = ref<number>(props.line.text.length)

watch(
  () => props.line.id,
  () => {
    draft.value = fullParams(props.line.params)
    textDraft.value = props.line.text
    inlineTagText.value = ''
    inlineTagAt.value = props.line.text.length
  },
)
watch(
  () => props.line.params,
  (value) => {
    draft.value = fullParams(value)
  },
  { deep: true },
)
watch(
  () => props.line.text,
  (value) => {
    if (value !== textDraft.value) textDraft.value = value
  },
)

const selectedRole = computed<StudioRole | null>(
  () => props.roles.find((role) => role.id === props.line.roleId) ?? null,
)
const voicedesignMode = computed(() => selectedRole.value?.voiceMode === 'voicedesign')
const textDirty = computed(() => textDraft.value.trim() !== props.line.text)
const textValid = computed(
  () => textDraft.value.trim().length > 0 && textDraft.value.trim().length <= 200,
)

function emitParams(next: FullStudioParams): void {
  draft.value = next
  emit('params', props.line.id, next)
}

function onRoleChange(event: Event): void {
  emit('role', props.line.id, (event.target as HTMLSelectElement).value)
}

function onSaveText(): void {
  if (!textValid.value || !textDirty.value) return
  emit('text', props.line.id, textDraft.value.trim())
}

function onTagClick(tag: string): void {
  emitParams(toggleEmotionTag(draft.value, tag))
}

function onIntensityChange(event: Event): void {
  const value = clampNumber(Number((event.target as HTMLInputElement).value), 0, 2)
  emitParams({ ...draft.value, emotion: { ...draft.value.emotion, intensity: value } })
}

function onGuideChange(event: Event): void {
  const value = (event.target as HTMLTextAreaElement).value.trim()
  emitParams({ ...draft.value, emotion: { ...draft.value.emotion, text: value } })
}

function onPitchChange(event: Event): void {
  const value = clampNumber(
    Number((event.target as HTMLInputElement).value),
    STUDIO_PITCH_UI_MIN,
    STUDIO_PITCH_UI_MAX,
  )
  emitParams({ ...draft.value, pitchSt: value })
}

function onRateChange(event: Event): void {
  const value = clampNumber(
    Number((event.target as HTMLInputElement).value),
    STUDIO_RATE_MIN,
    STUDIO_RATE_MAX,
  )
  emitParams({ ...draft.value, rate: value })
}

function onRateModeChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value
  const rateMode: StudioRateMode = raw === 'instruction' ? 'instruction' : 'atempo'
  emitParams({ ...draft.value, rateMode })
}

function onVolumeChange(event: Event): void {
  const value = clampNumber(
    Number((event.target as HTMLInputElement).value),
    STUDIO_VOLUME_MIN,
    STUDIO_VOLUME_MAX,
  )
  emitParams({ ...draft.value, volumeDb: value })
}

function onPauseChange(which: 'before' | 'after', event: Event): void {
  const value = Math.round(
    clampNumber(Number((event.target as HTMLInputElement).value), 0, STUDIO_PAUSE_MAX_MS),
  )
  emitParams(
    which === 'before'
      ? { ...draft.value, pauseBeforeMs: value }
      : { ...draft.value, pauseAfterMs: value },
  )
}

function addTag(tag: string, at: number): void {
  const next = addInlineTag(draft.value, props.line.text.length, at, tag)
  if (next === draft.value) return
  emitParams(next)
}

function onAddInlineTag(): void {
  const text = inlineTagText.value.trim()
  if (!text) return
  addTag(text, Number(inlineTagAt.value) || 0)
  inlineTagText.value = ''
}

function onRemoveInlineTag(index: number): void {
  emitParams(removeInlineTag(draft.value, index))
}

function onInlineTagAtChange(index: number, event: Event): void {
  const raw = Number((event.target as HTMLInputElement).value)
  const at = Math.round(
    clampNumber(
      Number.isFinite(raw) ? raw : 0,
      0,
      Math.max(0, props.line.text.length),
    ),
  )
  const inlineTags = draft.value.inlineTags
    .map((item, itemIndex) => (itemIndex === index ? { ...item, at } : item))
    .sort((a, b) => a.at - b.at)
  emitParams({ ...draft.value, inlineTags })
}

function takeSummary(take: StudioTake): string {
  const params = fullParams(take.params)
  const bits: string[] = []
  if (params.pitchSt) bits.push(`音高 ${params.pitchSt > 0 ? '+' : ''}${params.pitchSt.toFixed(2)}st`)
  if (params.rate !== 1) {
    const modeLabel = params.rateMode === 'instruction' ? '指令' : 'atempo'
    bits.push(`语速 ${params.rate}（${modeLabel}）`)
  }
  if (params.emotion.tags.length) bits.push(params.emotion.tags.join('/'))
  return bits.length ? bits.join(' · ') : '默认参数'
}
</script>

<template>
  <aside class="inspector" aria-label="句子检查器">
    <h2>句子详情</h2>

    <label class="field">
      <span>文本</span>
      <textarea
        id="inspector-text"
        v-model="textDraft"
        rows="3"
        maxlength="200"
      />
      <span class="hint">
        {{ textDraft.trim().length }}/200 · 修改文本会使已有音频过期
      </span>
      <button
        id="save-text"
        type="button"
        :disabled="!textDirty || !textValid || busy"
        @click="onSaveText"
      >
        保存文本
      </button>
    </label>

    <label class="field">
      <span>角色</span>
      <select id="line-role" :value="line.roleId ?? ''" :disabled="busy" @change="onRoleChange">
        <option value="">未分配（用旁白）</option>
        <option v-for="role in roles" :key="role.id" :value="role.id">
          {{ role.name }}
        </option>
      </select>
    </label>

    <div class="section">
      <div class="section-title">情绪 / 风格</div>
      <p v-if="voicedesignMode" class="hint warn">
        音色设计模式：只发送情绪标签与行内标签；强度/表演指导不会发送。语速在本地后处理生效。
      </p>
      <div class="chips">
        <template v-for="group in emotionGroups" :key="group.label">
          <button
            v-for="tag in group.tags"
            :key="tag"
            type="button"
            class="tag-chip"
            :class="{ active: draft.emotion.tags.includes(tag) }"
            :title="group.label"
            @click="onTagClick(tag)"
          >
            {{ tag }}
          </button>
        </template>
      </div>
      <label class="field inline">
        <span>强度</span>
        <input
          id="emotion-intensity"
          type="range"
          min="0"
          max="2"
          step="0.1"
          :value="draft.emotion.intensity"
          :disabled="voicedesignMode || busy"
          @change="onIntensityChange"
        />
        <span class="value">{{ draft.emotion.intensity.toFixed(1) }}</span>
      </label>
      <label class="field">
        <span>表演指导（自然语言）</span>
        <textarea
          id="emotion-guide"
          :value="draft.emotion.text"
          rows="2"
          maxlength="120"
          :disabled="voicedesignMode || busy"
          placeholder="例如：低声、尾音发颤"
          @change="onGuideChange"
        />
      </label>
    </div>

    <div class="section">
      <div class="section-title">音高与节奏</div>
      <label class="field inline">
        <span>音高偏移</span>
        <input
          id="pitch-st"
          type="number"
          :min="STUDIO_PITCH_UI_MIN"
          :max="STUDIO_PITCH_UI_MAX"
          :step="STUDIO_PITCH_STEP"
          :value="draft.pitchSt"
          :disabled="busy"
          @change="onPitchChange"
        />
        <span class="value">半音（整句移调，保持时长）</span>
      </label>
      <p class="hint">
        UI 限制 ±2（P0 听测：±4 起不可接受；±2 也可能有轻微失真）。
      </p>
      <label class="field inline">
        <span>语速</span>
        <input
          id="rate"
          type="number"
          :min="STUDIO_RATE_MIN"
          :max="STUDIO_RATE_MAX"
          step="0.05"
          :value="draft.rate"
          :disabled="busy"
          @change="onRateChange"
        />
        <span class="value">倍率（1.0 不变）</span>
      </label>
      <label class="field inline">
        <span>语速实现</span>
        <select id="rate-mode" :value="draft.rateMode" :disabled="busy" @change="onRateModeChange">
          <option v-for="item in STUDIO_RATE_MODE_OPTIONS" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </label>
      <p v-if="draft.rateMode === 'instruction' && voicedesignMode" class="hint warn">
        voicedesign 模式无法发送指令，语速实际按本地 atempo 处理。
      </p>
      <p v-else-if="draft.rateMode === 'instruction'" class="hint">
        MiMo 指令：听感更自然（听测 4–5/5），但时长误差大且可能吞字/读错（P0 实测 0.8 档偏慢约 31%）。
      </p>
      <p v-else class="hint">
        本地 atempo：时长精确（误差 ≤0.11%，听测自然度 3–4/5）。
      </p>
      <label class="field inline">
        <span>音量</span>
        <input
          id="volume-db"
          type="number"
          :min="STUDIO_VOLUME_MIN"
          :max="STUDIO_VOLUME_MAX"
          step="0.5"
          :value="draft.volumeDb"
          :disabled="busy"
          @change="onVolumeChange"
        />
        <span class="value">dB</span>
      </label>
      <label class="field inline">
        <span>句前停顿</span>
        <input
          id="pause-before"
          type="number"
          min="0"
          :max="STUDIO_PAUSE_MAX_MS"
          step="100"
          :value="draft.pauseBeforeMs"
          :disabled="busy"
          @change="(event) => onPauseChange('before', event)"
        />
        <span class="value">ms</span>
      </label>
      <label class="field inline">
        <span>句后停顿</span>
        <input
          id="pause-after"
          type="number"
          min="0"
          :max="STUDIO_PAUSE_MAX_MS"
          step="100"
          :value="draft.pauseAfterMs"
          :disabled="busy"
          @change="(event) => onPauseChange('after', event)"
        />
        <span class="value">ms</span>
      </label>
    </div>

    <div class="section">
      <div class="section-title">行内标签（MiMo 音频标签）</div>
      <div class="quick-tags">
        <button
          v-for="tag in QUICK_INLINE_TAGS"
          :key="tag"
          type="button"
          class="quick-tag"
          :disabled="busy"
          @click="addTag(tag, line.text.length)"
        >
          {{ tag }}
        </button>
      </div>
      <div class="inline-add">
        <input id="inline-tag-text" v-model="inlineTagText" placeholder="自定义标签，如（叹气）" maxlength="24" />
        <input
          id="inline-tag-at"
          v-model.number="inlineTagAt"
          type="number"
          min="0"
          :max="line.text.length"
          title="插入位置（原文字符偏移）"
        />
        <button id="add-inline-tag" type="button" :disabled="!inlineTagText.trim() || busy" @click="onAddInlineTag">
          添加
        </button>
      </div>
      <ul v-if="draft.inlineTags.length" class="inline-list">
        <li v-for="(item, index) in draft.inlineTags" :key="`${item.at}-${item.tag}-${index}`" class="inline-tag-item">
          <span>@</span>
          <input
            class="inline-tag-at"
            type="number"
            min="0"
            :max="line.text.length"
            :value="item.at"
            :disabled="busy"
            title="插入位置（原文字符偏移）；修改后按位置排序"
            @change="(event) => onInlineTagAtChange(index, event)"
          />
          <span>{{ item.tag }}</span>
          <button type="button" class="remove-tag" :disabled="busy" @click="onRemoveInlineTag(index)">×</button>
        </li>
      </ul>
    </div>

    <div class="actions">
      <button id="audition" type="button" :disabled="busy" @click="emit('audition')">试听</button>
      <button id="regenerate" type="button" :disabled="busy" @click="emit('regenerate')">重新生成</button>
      <button id="toggle-lock" type="button" :disabled="busy" @click="emit('lock')">
        {{ line.locked ? '解锁' : '锁定' }}
      </button>
    </div>
    <p v-if="saving" class="hint">正在保存参数…</p>
    <p v-if="saveError" class="hint error">参数保存失败：{{ saveError }}</p>

    <div class="section">
      <div class="section-title">生成历史（{{ takes.length }}）</div>
      <p v-if="!takes.length" class="hint">还没有生成记录。</p>
      <ul v-else class="takes">
        <li v-for="take in takes" :key="take.id" class="take-row" :class="{ selected: take.selected }">
          <span class="take-info">
            {{ takeSummary(take) }}
            <span v-if="take.selected" class="badge">当前</span>
            <span class="take-time">{{ take.createdAt }}</span>
          </span>
          <button type="button" class="take-play" @click="emit('play', take.audioUrl)">▶</button>
          <button type="button" class="take-select" :disabled="take.selected" @click="emit('select-take', take.id)">
            选回
          </button>
          <button type="button" class="take-delete" @click="emit('delete-take', take.id)">删除</button>
        </li>
      </ul>
    </div>
  </aside>
</template>

<style scoped>
.inspector {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow: auto;
}
.inline-tag-at {
  width: 52px;
  padding: 1px 4px;
  font-size: 12px;
}
.take-time {
  display: block;
  font-size: 10px;
  color: var(--muted);
}
h2 {
  margin: 0;
  font-size: 15px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.field.inline {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}
.field.inline span:first-child {
  min-width: 64px;
}
.field.inline input[type='number'] {
  width: 92px;
  padding: 3px 6px;
}
.field.inline input[type='range'] {
  flex: 1;
}
.value {
  color: var(--muted);
  font-size: 12px;
}
.field textarea,
.field select {
  width: 100%;
  padding: 5px 6px;
  font-size: 13px;
}
.hint {
  font-size: 12px;
  color: var(--muted);
  margin: 0;
}
.hint.warn {
  color: var(--warning);
}
.hint.error {
  color: var(--danger);
}
.section {
  border-top: 1px solid var(--border);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.tag-chip {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 10px;
  background: var(--surface-soft);
}
.tag-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.quick-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.quick-tag {
  font-size: 12px;
  padding: 2px 6px;
}
.inline-add {
  display: flex;
  gap: 4px;
}
.inline-add input {
  padding: 3px 6px;
  font-size: 12px;
  min-width: 0;
}
.inline-add input:first-child {
  flex: 1;
}
.inline-add input[type='number'] {
  width: 56px;
}
.inline-list,
.takes {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.inline-tag-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  background: var(--surface-soft);
  border-radius: 6px;
  padding: 2px 6px;
}
.inline-tag-item .remove-tag {
  margin-left: auto;
  padding: 0 6px;
}
.actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.actions button {
  font-size: 13px;
  padding: 5px 10px;
}
.take-row {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  padding: 4px 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
}
.take-row.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.take-info {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.badge {
  font-size: 10px;
  color: var(--accent);
  margin-left: 4px;
}
.take-row button {
  font-size: 11px;
  padding: 2px 5px;
}
</style>
