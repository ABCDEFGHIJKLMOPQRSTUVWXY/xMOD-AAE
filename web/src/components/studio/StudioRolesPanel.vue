<script setup lang="ts">
// 角色面板：角色列表 + 新增/编辑音色（M1 只开放 preset 与 voicedesign）。
import { computed, ref } from 'vue'
import type { StudioRole, StudioRoleCreateBody, StudioRolePatchBody } from '../../api/types'
import { PRESET_VOICES, describeRoleVoice } from '../../app/studioParams'

const props = defineProps<{
  roles: StudioRole[]
  narratorRoleId: string
  busy: boolean
}>()

const emit = defineEmits<{
  (e: 'create', payload: StudioRoleCreateBody): void
  (e: 'update', roleId: string, changes: StudioRolePatchBody): void
  (e: 'remove', roleId: string): void
}>()

const editingId = ref<string | null>(null)
const name = ref('')
const alias = ref('')
const voiceMode = ref<'preset' | 'voicedesign'>('preset')
const voiceId = ref(PRESET_VOICES[0].id)
const voiceDescription = ref('')

const canSave = computed(() => {
  if (props.busy || !name.value.trim()) return false
  if (voiceMode.value === 'preset') return Boolean(voiceId.value)
  return Boolean(voiceDescription.value.trim())
})

function resetForm(): void {
  editingId.value = null
  name.value = ''
  alias.value = ''
  voiceMode.value = 'preset'
  voiceId.value = PRESET_VOICES[0].id
  voiceDescription.value = ''
}

function startEdit(role: StudioRole): void {
  editingId.value = role.id
  name.value = role.name
  alias.value = role.alias
  voiceMode.value = role.voiceMode === 'voicedesign' ? 'voicedesign' : 'preset'
  voiceId.value = role.voiceId || PRESET_VOICES[0].id
  voiceDescription.value = role.voiceDescription
}

function save(): void {
  if (!canSave.value) return
  const base = {
    name: name.value.trim(),
    alias: alias.value.trim(),
    voiceMode: voiceMode.value,
    voiceId: voiceMode.value === 'preset' ? voiceId.value : '',
    voiceDescription: voiceMode.value === 'voicedesign' ? voiceDescription.value.trim() : '',
  }
  if (editingId.value) {
    emit('update', editingId.value, base)
  } else {
    emit('create', base)
  }
  resetForm()
}

function remove(role: StudioRole): void {
  if (role.id === props.narratorRoleId || props.busy) return
  emit('remove', role.id)
}
</script>

<template>
  <section class="roles-panel" aria-label="角色与音色">
    <h2>角色</h2>
    <ul class="role-list">
      <li v-for="role in roles" :key="role.id" class="role-row" :data-role-id="role.id">
        <span class="dot" :style="{ background: role.color || '#94a3b8' }" aria-hidden="true" />
        <div class="role-info">
          <div class="role-name">
            {{ role.name }}
            <span v-if="role.id === narratorRoleId" class="badge">旁白</span>
          </div>
          <div class="role-voice">{{ describeRoleVoice(role) }}</div>
          <div v-if="role.alias" class="role-alias">别名：{{ role.alias }}</div>
        </div>
        <div class="role-actions">
          <button type="button" class="role-edit" :disabled="busy" @click="startEdit(role)">编辑</button>
          <button
            type="button"
            class="role-delete"
            :disabled="busy || role.id === narratorRoleId"
            :title="role.id === narratorRoleId ? '旁白角色不可删除' : '删除角色'"
            @click="remove(role)"
          >
            删除
          </button>
        </div>
      </li>
    </ul>

    <form class="role-form" @submit.prevent="save">
      <h3>{{ editingId ? '编辑角色' : '新增角色' }}</h3>
      <label class="field">
        <span>名字</span>
        <input id="role-name" v-model="name" maxlength="40" placeholder="如：李明" />
      </label>
      <label class="field">
        <span>别名（用于自动分角色，逗号分隔）</span>
        <input id="role-alias" v-model="alias" maxlength="120" placeholder="如：明哥,小明" />
      </label>
      <label class="field">
        <span>音色方式</span>
        <select id="role-mode" v-model="voiceMode">
          <option value="preset">预置音色</option>
          <option value="voicedesign">文字设计音色（MiMo voicedesign）</option>
        </select>
      </label>
      <label v-if="voiceMode === 'preset'" class="field">
        <span>预置音色</span>
        <select id="role-voice" v-model="voiceId">
          <option v-for="voice in PRESET_VOICES" :key="voice.id" :value="voice.id">
            {{ voice.label }}
          </option>
        </select>
      </label>
      <label v-else class="field">
        <span>音色描述（自然语言）</span>
        <textarea
          id="role-desc"
          v-model="voiceDescription"
          rows="2"
          maxlength="2000"
          placeholder="如：低沉沙哑的中年男声，语速偏慢"
        />
      </label>
      <div class="form-actions">
        <button id="save-role" type="submit" :disabled="!canSave">{{ editingId ? '保存修改' : '添加角色' }}</button>
        <button v-if="editingId" id="cancel-role" type="button" :disabled="busy" @click="resetForm">取消</button>
      </div>
    </form>
  </section>
</template>

<style scoped>
.roles-panel {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow: auto;
}
h2 {
  margin: 0;
  font-size: 15px;
}
h3 {
  margin: 0;
  font-size: 13px;
}
.role-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.role-row {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
}
.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  margin-top: 4px;
  flex: none;
}
.role-info {
  flex: 1;
  min-width: 0;
}
.role-name {
  font-size: 13px;
  font-weight: 600;
}
.badge {
  font-size: 10px;
  font-weight: 400;
  color: var(--accent);
  border: 1px solid var(--accent);
  border-radius: 6px;
  padding: 0 4px;
  margin-left: 4px;
}
.role-voice,
.role-alias {
  font-size: 11px;
  color: var(--muted);
  word-break: break-word;
}
.role-actions {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.role-actions button {
  font-size: 11px;
  padding: 2px 6px;
}
.role-form {
  border-top: 1px solid var(--border);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  color: var(--muted);
}
.field input,
.field select,
.field textarea {
  padding: 4px 6px;
  font-size: 12px;
  width: 100%;
}
.form-actions {
  display: flex;
  gap: 6px;
}
.form-actions button {
  font-size: 12px;
  padding: 4px 8px;
}
</style>
