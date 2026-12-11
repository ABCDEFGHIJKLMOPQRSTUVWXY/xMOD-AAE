<script setup lang="ts">
// 顶部导航（P4-01）：书架 / 任务 / 设置 + 实时连接状态。
import { NAV_ITEMS } from '../app/navigation'
import type { NavItem } from '../app/navigation'

defineProps<{ active: NavItem['key']; sseConnected: boolean }>()
const emit = defineEmits<{ (e: 'navigate', key: NavItem['key']): void }>()
</script>

<template>
  <nav class="app-nav" aria-label="主导航">
    <span class="brand">xMOD-AAE</span>
    <button
      v-for="item in NAV_ITEMS"
      :key="item.key"
      class="tab"
      :class="{ active: item.key === active }"
      :aria-current="item.key === active ? 'page' : undefined"
      type="button"
      @click="emit('navigate', item.key)"
    >
      <span class="icon" aria-hidden="true">{{ item.icon }}</span>
      {{ item.label }}
    </button>
    <span class="spacer" />
    <span
      class="conn"
      :class="sseConnected ? 'ok' : 'degraded'"
      :title="sseConnected ? '实时事件已连接' : '实时连接断开，正在轮询'"
    >
      {{ sseConnected ? '实时连接' : '轮询模式' }}
    </span>
  </nav>
</template>

<style scoped>
.app-nav {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 54px;
  flex: none;
  flex-wrap: wrap;
  padding: 7px clamp(10px, 2.5vw, 28px);
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  user-select: none;
}
.brand {
  font-weight: 700;
  margin-right: clamp(2px, 2vw, 18px);
  letter-spacing: 0.5px;
}
.tab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  font-size: 13px;
  cursor: pointer;
  color: inherit;
}
.tab:hover {
  background: var(--surface-soft);
}
.tab.active {
  border-color: var(--border);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.spacer {
  flex: 1;
}
.conn {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 10px;
}
.conn.ok {
  color: var(--success);
  background: rgba(24, 160, 88, 0.12);
}
.conn.degraded {
  color: var(--warning);
  background: rgba(208, 140, 48, 0.14);
}
@media (max-width: 430px) {
  .icon { display: none; }
  .tab { padding-inline: 7px; }
  .conn { padding-inline: 4px; }
}
</style>
