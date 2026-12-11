<script setup lang="ts">
// 迁移待确认面板（P4-06）：未映射记录必须可见，并能一键定位/人工归属。
import type { MappingPendingItem } from '../api/types'

defineProps<{
  items: MappingPendingItem[]
  loading: boolean
  error: string | null
}>()
const emit = defineEmits<{
  (e: 'locate', item: MappingPendingItem): void
  (e: 'assign', item: MappingPendingItem): void
  (e: 'refresh'): void
}>()

const REASON_LABELS: Record<string, string> = {
  ambiguous: '多个候选，未自动合并',
  no_candidate: '新修订中没有对应位置',
  already_mapped: '目标位置已被占用',
}

const KIND_LABELS: Record<string, string> = {
  segment: '对白归属',
  progress: '阅读进度',
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind
}

function reasonLabel(reason: string): string {
  return REASON_LABELS[reason] ?? reason
}

function locationText(item: MappingPendingItem): string {
  if (item.chapterIndex === null || item.chapterIndex === undefined) {
    return item.fromRef
  }
  const chapter = `第 ${item.chapterIndex + 1} 章`
  if (item.kind !== 'segment' || item.paraIndex === null || item.paraIndex === undefined) {
    return `${chapter}（进度）`
  }
  const span =
    item.spanIndex === null || item.spanIndex === undefined || item.spanIndex < 0
      ? '旁白'
      : `第 ${item.spanIndex + 1} 句`
  return `${chapter} · 段 ${item.paraIndex} · ${span}`
}
</script>

<template>
  <section class="mapping-panel">
    <div class="heading">
      <span>待确认（{{ items.length }}）</span>
      <button type="button" :disabled="loading" @click="emit('refresh')">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </div>
    <div v-if="error" class="error">{{ error }}</div>
    <div v-else-if="items.length === 0 && !loading" class="empty">
      没有待确认记录；未映射项会显示在这里。
    </div>
    <div v-for="item in items" :key="item.id" class="item">
      <div class="meta">
        <span class="kind">{{ kindLabel(item.kind) }}</span>
        <span class="reason">{{ reasonLabel(item.reason) }}</span>
      </div>
      <div class="location">{{ locationText(item) }}</div>
      <div v-if="(item.candidates ?? []).length" class="candidates">
        候选：{{ (item.candidates ?? []).join('、') }}
      </div>
      <div class="actions">
        <button type="button" @click="emit('locate', item)">定位</button>
        <button
          v-if="item.kind === 'segment'"
          type="button"
          @click="emit('assign', item)"
        >
          指定角色…
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.mapping-panel {
  min-height: 0;
  overflow-y: auto;
  border-top: 1px solid rgba(128, 128, 128, 0.25);
  padding: 8px 0;
}
.heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 12px 8px;
  font-size: 14px;
  font-weight: 600;
}
.heading button {
  font-size: 12px;
  font-weight: 400;
  padding: 2px 8px;
  cursor: pointer;
}
.empty {
  color: var(--muted);
  font-size: 12px;
  padding: 4px 12px;
}
.error {
  color: #d03050;
  font-size: 12px;
  padding: 4px 12px;
}
.item {
  padding: 5px 12px 7px;
  font-size: 12px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.12);
}
.meta {
  display: flex;
  gap: 6px;
  color: var(--muted);
}
.reason {
  color: #a86a10;
}
.location {
  margin-top: 2px;
  color: #333;
}
.candidates {
  color: var(--muted);
  word-break: break-all;
}
.actions {
  display: flex;
  gap: 4px;
  margin-top: 4px;
}
.actions button {
  font-size: 11px;
  padding: 1px 6px;
  cursor: pointer;
}
</style>
