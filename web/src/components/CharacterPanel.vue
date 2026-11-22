<script setup lang="ts">
// 角色面板（右栏）：复用 sort_characters 语义的角色概览。
import { computed } from 'vue'
import type { Character } from '../api/types'
import { sortCharacters } from './characters'

const props = defineProps<{ characters: Character[] }>()

const sorted = computed(() => sortCharacters(props.characters))
</script>

<template>
  <div class="character-panel">
    <div class="heading">角色（{{ sorted.length }}）</div>
    <div v-if="sorted.length === 0" class="empty">尚未分析角色</div>
    <div v-for="c in sorted" :key="c.id" class="row">
      <span class="name">{{ c.name }}</span>
      <span class="role">{{ c.role_type }}</span>
      <span v-if="c.voice_id" class="voice">{{ c.voice_id }}</span>
    </div>
  </div>
</template>

<style scoped>
.character-panel {
  height: 100%;
  overflow-y: auto;
  padding: 8px 0;
}
.heading {
  font-weight: 600;
  padding: 4px 12px 8px;
  font-size: 14px;
}
.empty {
  color: #999;
  font-size: 13px;
  padding: 4px 12px;
}
.row {
  padding: 4px 12px;
  font-size: 13px;
  display: flex;
  gap: 8px;
  align-items: baseline;
}
.name {
  font-weight: 600;
}
.role {
  color: #888;
}
.voice {
  color: #18a058;
  font-size: 12px;
  word-break: break-all;
}
</style>
