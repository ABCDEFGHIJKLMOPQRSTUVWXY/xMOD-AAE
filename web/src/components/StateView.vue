<script setup lang="ts">
// 统一加载/空/错误态（P4-01）：页面只决定文案，重试按钮只在可重试时出现。
import type { AsyncPhase } from '../app/async'
import type { ErrorInfo } from '../app/errors'

withDefaults(
  defineProps<{
    phase: AsyncPhase
    loadingText?: string
    emptyText?: string
    error?: ErrorInfo | null
    /** 覆盖错误是否可重试（默认跟随 ErrorInfo.retryable）。 */
    retryable?: boolean
  }>(),
  {
    loadingText: '加载中…',
    emptyText: '暂无内容',
    error: null,
    retryable: undefined,
  },
)

const emit = defineEmits<{ (e: 'retry'): void }>()
</script>

<template>
  <div v-if="phase === 'loading' || phase === 'idle'" class="state loading">
    <span class="spinner" aria-hidden="true" />
    <span>{{ loadingText }}</span>
  </div>
  <div v-else-if="phase === 'empty'" class="state empty">{{ emptyText }}</div>
  <div v-else-if="phase === 'error'" class="state error">
    <div class="title">{{ error?.title || '加载失败' }}</div>
    <div v-if="error?.message" class="message">{{ error.message }}</div>
    <div v-if="error?.code" class="code">错误码：{{ error.code }}</div>
    <button
      v-if="retryable ?? error?.retryable"
      class="retry"
      type="button"
      @click="emit('retry')"
    >
      重试
    </button>
  </div>
</template>

<style scoped>
.state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 20px;
  color: #666;
  font-size: 14px;
}
.state.loading {
  flex-direction: row;
}
.spinner {
  width: 16px;
  height: 16px;
  border: 2px solid rgba(128, 128, 128, 0.35);
  border-top-color: #18a058;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.state.error .title {
  color: #d03050;
  font-weight: 600;
}
.state.error .message {
  max-width: 560px;
  text-align: center;
  line-height: 1.6;
}
.state.error .code {
  color: #999;
  font-size: 12px;
}
.retry {
  margin-top: 4px;
  padding: 4px 16px;
  cursor: pointer;
}
</style>
