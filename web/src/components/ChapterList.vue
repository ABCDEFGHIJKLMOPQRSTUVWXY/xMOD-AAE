<script setup lang="ts">
// 章节目录（左栏）。
defineProps<{ items: { index: number; title: string }[]; current: number }>()
const emit = defineEmits<{ (e: 'select', index: number): void; (e: 'dbl', index: number): void }>()
</script>

<template>
  <div class="chapter-list">
    <div class="heading">章节</div>
    <ul>
      <li
        v-for="item in items"
        :key="item.index"
        :class="{ active: item.index === current }"
        @click="emit('select', item.index)"
        @dblclick="emit('dbl', item.index)"
      >
        {{ item.title }}
      </li>
    </ul>
  </div>
</template>

<style scoped>
.chapter-list {
  height: 100%;
  overflow-y: auto;
  padding: 8px 0;
}
.heading {
  font-weight: 600;
  padding: 4px 12px 8px;
  font-size: 14px;
}
ul {
  list-style: none;
  margin: 0;
  padding: 0;
}
li {
  padding: 4px 12px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
li:hover {
  background: rgba(128, 128, 128, 0.12);
}
li.active {
  background: rgba(24, 160, 88, 0.18);
  font-weight: 600;
}
</style>
