<script setup lang="ts">
// 顶部导航（P4-01）：书架 / 任务 / 设置 + 实时连接状态。
import { NAV_ITEMS } from '../app/navigation'
import type { NavItem } from '../app/navigation'

defineProps<{ active: NavItem['key']; sseConnected: boolean }>()
const emit = defineEmits<{ (e: 'navigate', key: NavItem['key']): void }>()
</script>

<template>
  <nav class="app-nav">
    <span class="brand">xMOD-AAE</span>
    <button
      v-for="item in NAV_ITEMS"
      :key="item.key"
      class="tab"
      :class="{ active: item.key === active }"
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
  height: 44px;
  padding: 0 12px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.25);
  user-select: none;
}
.brand {
  font-weight: 700;
  margin-right: 12px;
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
  background: rgba(128, 128, 128, 0.12);
}
.tab.active {
  border-color: rgba(24, 160, 88, 0.55);
  background: rgba(24, 160, 88, 0.12);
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
  color: #18a058;
  background: rgba(24, 160, 88, 0.12);
}
.conn.degraded {
  color: #d08c30;
  background: rgba(208, 140, 48, 0.14);
}
</style>
