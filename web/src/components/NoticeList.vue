<script setup lang="ts">
// 全局通知条（P4-01）：跨页面的后台结果/失败反馈。页面内错误仍走 StateView。
import { useUiStore } from '../stores/ui'

const ui = useUiStore()
</script>

<template>
  <div class="notices" aria-live="polite">
    <div
      v-for="notice in ui.notices"
      :key="notice.id"
      class="notice"
      :class="notice.level"
    >
      <span class="text">{{ notice.message }}</span>
      <button class="close" type="button" title="关闭" @click="ui.dismiss(notice.id)">
        ×
      </button>
    </div>
  </div>
</template>

<style scoped>
.notices {
  position: fixed;
  top: 52px;
  right: 16px;
  z-index: 2000;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-width: 420px;
}
.notice {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.5;
  color: #222;
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.12);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.12);
}
.notice.info {
  border-left: 3px solid #2080f0;
}
.notice.success {
  border-left: 3px solid #18a058;
}
.notice.warning {
  border-left: 3px solid #d08c30;
}
.notice.error {
  border-left: 3px solid #d03050;
}
.notice .text {
  flex: 1;
  word-break: break-word;
}
.notice .close {
  border: none;
  background: transparent;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
  color: #888;
}
</style>
