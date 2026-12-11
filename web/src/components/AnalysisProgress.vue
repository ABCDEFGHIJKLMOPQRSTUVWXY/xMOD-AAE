<script setup lang="ts">
import { computed } from 'vue'
import type { AnalysisStatus } from '../api/types'
import { describePhase, progressPercent } from '../app/analysisPhases'

const props = defineProps<{ status: AnalysisStatus }>()
const percent = computed(() => progressPercent(props.status.current, props.status.total))
const label = computed(() => describePhase(props.status.phase)?.label ?? '分析中')
</script>

<template>
  <div class="analysis-progress">
    <div class="progress-caption">
      <strong>{{ label }}</strong>
      <span v-if="status.message">{{ status.message }}</span>
      <b v-if="status.total" class="count">{{ status.current ?? 0 }} / {{ status.total }} 块 · {{ percent }}%</b>
    </div>
    <progress
      aria-label="文本分析进度"
      max="100"
      :value="status.total ? percent : undefined"
    />
  </div>
</template>

<style scoped>
.analysis-progress {
  display: grid;
  gap: 6px;
  color: var(--muted);
  font-size: 13px;
}
.progress-caption {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 3px 12px;
}
strong { color: var(--accent); }
.count {
  margin-inline-start: auto;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}
progress {
  width: 100%;
  height: 8px;
  accent-color: var(--accent);
}
</style>
