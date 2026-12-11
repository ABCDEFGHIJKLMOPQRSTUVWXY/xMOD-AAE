<script setup lang="ts">
// 指定角色对话框（复用角色排序）：选既有角色 / 新建角色 / 清除归属。
import { computed, ref } from 'vue'
import type { Character } from '../api/types'
import { sortCharacters } from './characters'

const props = defineProps<{
  characters: Character[]
  currentSpeaker?: string | null
}>()
const emit = defineEmits<{
  (e: 'confirm', payload: { mode: 'character' | 'new' | 'clear'; characterId?: number; name?: string }): void
  (e: 'cancel'): void
}>()

const sorted = computed(() => sortCharacters(props.characters))
const selectedId = ref<number | null>(null)
const newName = ref('')

function choose(c: Character) {
  selectedId.value = c.id
  newName.value = ''
}

function confirm() {
  if (newName.value.trim()) {
    emit('confirm', { mode: 'new', name: newName.value.trim() })
    return
  }
  if (selectedId.value !== null) {
    emit('confirm', { mode: 'character', characterId: selectedId.value })
    return
  }
  emit('confirm', { mode: 'new', name: '' })
}
</script>

<template>
  <div class="overlay" @click.self="emit('cancel')">
    <div class="dialog">
      <div class="title">指定角色</div>
      <div v-if="currentSpeaker" class="current">当前：{{ currentSpeaker }}</div>
      <div class="list">
        <button
          v-for="c in sorted"
          :key="c.id"
          class="item"
          :class="{ active: selectedId === c.id }"
          @click="choose(c)"
        >
          <span>{{ c.name }}</span>
          <span v-if="c.voice_id" class="voice">{{ c.voice_id }}</span>
        </button>
      </div>
      <div class="new-row">
        <input
          v-model="newName"
          placeholder="新建角色名（填写即按新建处理）"
          @click.stop
        />
      </div>
      <div class="actions">
        <button class="primary" @click="confirm">确定</button>
        <button class="clear" @click="emit('confirm', { mode: 'clear' })">清除归属</button>
        <button @click="emit('cancel')">取消</button>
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
  width: min(380px, calc(100% - 24px));
  max-height: 70dvh;
  display: flex;
  flex-direction: column;
  background: #fff;
  color: #222;
  border-radius: 8px;
  padding: 14px;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.25);
}
.title {
  font-weight: 700;
  margin-bottom: 8px;
}
.current {
  font-size: 12px;
  color: #888;
  margin-bottom: 8px;
}
.list {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}
.item {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  text-align: left;
  border: 1px solid transparent;
  border-radius: 4px;
  cursor: pointer;
  font-size: 13px;
}
.item.active {
  border-color: #18a058;
  background: rgba(24, 160, 88, 0.12);
}
.voice {
  color: #18a058;
  font-size: 12px;
}
.new-row input {
  width: 100%;
  padding: 6px 8px;
  box-sizing: border-box;
}
.actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 12px;
}
.actions button {
  cursor: pointer;
}
.primary {
  font-weight: 600;
}
.clear {
  color: #d03050;
}
</style>
