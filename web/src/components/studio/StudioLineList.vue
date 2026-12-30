<script setup lang="ts">
// 句子列表：角色色标/角色分派、状态、时长、试听/生成/锁定。
import {
  formatDuration,
  statusLabel,
} from '../../app/studioParams'
import type { StudioLine, StudioRole } from '../../api/types'

const props = defineProps<{
  lines: StudioLine[]
  roles: StudioRole[]
  narratorRoleId: string
  selectedId: string | null
  busyLineId: string | null
}>()

const emit = defineEmits<{
  (e: 'select', lineId: string): void
  (e: 'play', lineId: string): void
  (e: 'render', lineId: string, force: boolean): void
  (e: 'lock', lineId: string): void
  (e: 'role', lineId: string, roleId: string): void
}>()

function colorFor(line: StudioLine): string {
  const role =
    props.roles.find((item) => item.id === line.roleId) ??
    props.roles.find((item) => item.id === props.narratorRoleId)
  return role?.color || '#94a3b8'
}

function effectiveRoleId(line: StudioLine): string {
  return line.roleId ?? ''
}

function renderLabel(line: StudioLine): string {
  if (props.busyLineId === line.id) return '生成中…'
  if (line.status === 'ok') return '重生成'
  if (line.status === 'stale') return '更新'
  if (line.status === 'failed') return '重试'
  return '生成'
}

function onRoleChange(lineId: string, event: Event): void {
  const value = (event.target as HTMLSelectElement).value
  emit('role', lineId, value)
}

function render(line: StudioLine): void {
  // 「重生成」在已生成且参数未变时强制重掷骰子（新 take）；其余走缓存/新参数
  emit('render', line.id, line.status === 'ok')
}
</script>

<template>
  <div class="line-list" role="list" aria-label="句子列表">
    <div v-if="!lines.length" class="empty">还没有句子</div>
    <div
      v-for="line in lines"
      :key="line.id"
      class="line-row"
      :class="{ selected: line.id === selectedId, locked: line.locked }"
      :data-line-id="line.id"
      role="listitem"
      @click="emit('select', line.id)"
    >
      <div class="row-main">
        <span class="idx">{{ line.idx + 1 }}</span>
        <span class="dot" :style="{ background: colorFor(line) }" aria-hidden="true" />
        <select
          class="role-select"
          :value="effectiveRoleId(line)"
          aria-label="句子角色"
          @click.stop
          @change="onRoleChange(line.id, $event)"
        >
          <option value="">未分配（用旁白）</option>
          <option v-for="role in roles" :key="role.id" :value="role.id">
            {{ role.name }}
          </option>
        </select>
        <span class="kind" :class="line.kind">
          {{ line.kind === 'dialogue' ? '对白' : '旁白' }}
        </span>
        <span v-if="line.locked" class="lock-mark" title="已锁定">🔒</span>
      </div>
      <div class="row-text">{{ line.text }}</div>
      <div class="row-side">
        <span class="status" :class="line.status" :title="line.error || statusLabel(line.status)">
          {{ statusLabel(line.status) }}
        </span>
        <span class="duration">{{ formatDuration(line.durationMs) }}</span>
        <button
          type="button"
          class="play"
          title="播放这一句"
          :disabled="!line.audioUrl || line.status !== 'ok' || busyLineId === line.id"
          @click.stop="emit('play', line.id)"
        >
          ▶
        </button>
        <button
          type="button"
          class="render"
          :disabled="busyLineId === line.id"
          @click.stop="render(line)"
        >
          {{ renderLabel(line) }}
        </button>
        <button
          type="button"
          class="lock"
          :title="line.locked ? '解锁' : '锁定'"
          @click.stop="emit('lock', line.id)"
        >
          {{ line.locked ? '🔒' : '🔓' }}
        </button>
      </div>
      <div v-if="line.error" class="row-error">{{ line.error }}</div>
    </div>
  </div>
</template>

<style scoped>
.line-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.empty {
  color: var(--muted);
  padding: 18px;
  text-align: center;
}
.line-row {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  padding: 8px 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  cursor: pointer;
}
.line-row:hover {
  border-color: var(--accent);
}
.line-row.selected {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent-soft) inset;
  background: var(--accent-soft);
}
.line-row.locked {
  opacity: 0.92;
}
.row-main {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 320px;
  min-width: 0;
}
.idx {
  color: var(--muted);
  font-size: 12px;
  min-width: 20px;
}
.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
}
.role-select {
  max-width: 140px;
  font-size: 12px;
  padding: 2px 4px;
}
.kind {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 8px;
  background: var(--surface-soft);
  color: var(--muted);
  border: 1px solid var(--border);
}
.kind.dialogue {
  color: var(--accent);
  background: var(--accent-soft);
}
.row-text {
  flex: 1 1 100%;
  order: 3;
  font-size: 14px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
}
.row-side {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}
.status {
  font-size: 12px;
  padding: 1px 7px;
  border-radius: 8px;
}
.status.ok {
  color: var(--success);
  background: rgba(24, 160, 88, 0.12);
}
.status.stale {
  color: var(--warning);
  background: rgba(208, 140, 48, 0.16);
}
.status.failed {
  color: var(--danger);
  background: rgba(208, 48, 80, 0.12);
}
.status.pending {
  color: var(--muted);
  background: var(--surface-soft);
}
.duration {
  font-size: 12px;
  color: var(--muted);
  min-width: 34px;
  text-align: right;
}
.row-side button {
  font-size: 12px;
  padding: 3px 7px;
  min-height: 26px;
}
.row-error {
  flex: 1 1 100%;
  order: 4;
  color: var(--danger);
  font-size: 12px;
  word-break: break-word;
}
</style>
