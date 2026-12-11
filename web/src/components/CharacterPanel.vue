<script setup lang="ts">
// 角色面板（右栏，P4-06）：角色/别名/音色 + 改名/音色/试听入口。
//
// 只负责展示与发事件；写入由 ReaderPage 调用 store/service（避免面板各自发请求）。
import { computed } from 'vue'
import type { Character } from '../api/types'
import { MIMO_DRIVER, voiceDescription } from '../app/mimoVoice'
import { sortCharacters } from './characters'

const props = defineProps<{ characters: Character[] }>()
const emit = defineEmits<{
  (e: 'rename', character: Character): void
  (e: 'edit-voice', character: Character): void
  (e: 'preview', character: Character): void
  (e: 'auto-assign'): void
}>()

const sorted = computed(() => sortCharacters(props.characters))

function aliasesOf(character: Character): string {
  return (character.aliases ?? []).join('、')
}
</script>

<template>
  <section class="character-panel">
    <div class="heading">
      <span>角色（{{ sorted.length }}）</span>
      <button class="auto" type="button" title="只给尚未配音的角色自动分配" @click="emit('auto-assign')">
        自动配音
      </button>
    </div>
    <div v-if="sorted.length === 0" class="empty">尚未分析角色</div>
    <div v-for="character in sorted" :key="character.id" class="row">
      <div class="line">
        <span class="name">{{ character.name }}</span>
        <span v-if="character.role_type" class="role">{{ character.role_type }}</span>
      </div>
      <div v-if="aliasesOf(character)" class="aliases">别名：{{ aliasesOf(character) }}</div>
      <div class="line">
        <span v-if="character.driver === MIMO_DRIVER && voiceDescription(character.voice_params)"
          class="voice" :title="voiceDescription(character.voice_params)"
        >MiMo 音色设计</span>
        <span v-else-if="character.voice_id" class="voice">{{ character.voice_id }}</span>
        <span v-else class="voice missing">未配音</span>
        <span class="actions">
          <button type="button" title="改名（音色不变）" @click="emit('rename', character)">改名</button>
          <button type="button" title="选择音色" @click="emit('edit-voice', character)">音色</button>
          <button
            type="button"
            :disabled="!character.voice_id"
            title="试听（不进入正文播放队列）"
            @click="emit('preview', character)"
          >
            试听
          </button>
        </span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.character-panel {
  min-height: 0;
  overflow-y: auto;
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
.auto {
  font-size: 12px;
  font-weight: 400;
  padding: 2px 8px;
  cursor: pointer;
}
.empty {
  color: var(--muted);
  font-size: 13px;
  padding: 4px 12px;
}
.row {
  padding: 5px 12px 7px;
  font-size: 13px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.12);
}
.line {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.name {
  font-weight: 600;
}
.role {
  color: var(--muted);
}
.aliases {
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
}
.voice {
  color: var(--success);
  font-size: 12px;
  word-break: break-all;
}
.voice.missing {
  color: var(--warning);
}
.actions {
  margin-left: auto;
  display: inline-flex;
  gap: 4px;
}
.actions button {
  font-size: 11px;
  padding: 1px 6px;
  cursor: pointer;
}
</style>
