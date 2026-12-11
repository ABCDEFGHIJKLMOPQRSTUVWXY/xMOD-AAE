<script setup lang="ts">
// 任务页（P4-04）：全量分析/取消/继续，以及任务阶段的解释与刷新恢复。
//
// 数据来源：GET /analysis/status + SSE analysis_status/progress/done。
// 关键语义：cancelling ≠ cancelled；partial/interrupted 不是「完成」；旧 job 的
// 事件由 store 丢弃（mergeAnalysisStatus），这里只渲染当前任务。
import { computed, onMounted, ref } from 'vue'
import {
  bookAnalysisLabel,
  describePhase,
  isActivePhase,
} from '../app/analysisPhases'
import { describeError } from '../app/errors'
import type { ErrorInfo } from '../app/errors'
import StateView from '../components/StateView.vue'
import AnalysisProgress from '../components/AnalysisProgress.vue'
import { useAnalysisStore } from '../stores/analysis'
import { useBookStore } from '../stores/book'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'

const emit = defineEmits<{ (e: 'open-book', bookId: string): void }>()

const analysis = useAnalysisStore()
const bookStore = useBookStore()
const settings = useSettingsStore()
const ui = useUiStore()

const loading = ref(true)
const loadError = ref<ErrorInfo | null>(null)
const starting = ref(false)
const selectedBookId = ref<string | null>(null)

const status = computed(() => analysis.status)
const phase = computed(() => String(status.value.phase ?? ''))
const meta = computed(() => describePhase(phase.value))
const active = computed(
  () => phase.value ? isActivePhase(phase.value) : status.value.state === 'running',
)
const budget = computed(() => Number(settings.values.budget_tokens || 0))
const jobLabel = computed(() =>
  status.value.jobId ? status.value.jobId.slice(0, 8) : '—',
)
const selectedBook = computed(
  () => bookStore.books.find((book) => book.id === selectedBookId.value) ?? null,
)
const canStart = computed(
  () => !!selectedBookId.value && !active.value && !starting.value,
)
const canContinue = computed(
  () =>
    !!status.value.bookId &&
    ['interrupted', 'failed', 'cancelled', 'partial'].includes(phase.value) &&
    !active.value,
)

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    await Promise.all([
      analysis.refresh(),
      bookStore.loadBooks(true),
      settings.load().catch(() => undefined),
    ])
    if (!selectedBookId.value) {
      selectedBookId.value =
        status.value.bookId ?? bookStore.books[0]?.id ?? null
    }
  } catch (error) {
    loadError.value = describeError(error)
  } finally {
    loading.value = false
  }
}

async function startAnalysis(): Promise<void> {
  const bookId = selectedBookId.value
  if (!bookId) return
  starting.value = true
  try {
    await analysis.start(bookId)
    ui.notify('info', '已开始全量分析')
  } catch (error) {
    ui.reportError(error, '启动分析失败')
  } finally {
    starting.value = false
  }
}

async function continueAnalysis(): Promise<void> {
  const bookId = status.value.bookId ?? selectedBookId.value
  if (!bookId) return
  starting.value = true
  try {
    await analysis.start(bookId)
    ui.notify('info', '已重新排队分析（新任务）')
  } catch (error) {
    ui.reportError(error, '继续分析失败')
  } finally {
    starting.value = false
  }
}

async function cancelAnalysis(): Promise<void> {
  await analysis.cancel()
}

function openBook(): void {
  const bookId = status.value.bookId ?? selectedBookId.value
  if (bookId) emit('open-book', bookId)
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="tasks-page">
    <header class="page-header">
      <h1>任务</h1>
      <button type="button" :disabled="loading" @click="load">刷新状态</button>
    </header>

    <StateView
      v-if="loading || loadError"
      :phase="loadError ? 'error' : 'loading'"
      :error="loadError"
      loading-text="正在读取任务状态…"
      @retry="load"
    />
    <template v-else>
      <section class="card status-card">
        <div class="status-head">
          <span class="phase" :class="meta?.tone ?? 'info'">
            {{ meta?.label ?? '空闲' }}
          </span>
          <span class="job">任务 {{ jobLabel }}</span>
          <span v-if="status.bookId" class="book">
            {{ bookStore.books.find((b) => b.id === status.bookId)?.title ?? status.bookId }}
          </span>
          <span v-if="status.kind" class="kind">
            {{ status.kind === 'reanalyze' ? '局部重分析' : '全量分析' }}
          </span>
        </div>

        <p v-if="meta" class="detail">{{ meta.detail }}</p>
        <p v-else class="detail">当前没有分析任务。选择一本书后开始全量分析。</p>

        <AnalysisProgress v-if="active" :status="status" />

        <p v-else-if="status.message" class="result">{{ status.message }}</p>
        <p v-if="status.error" class="error-text">错误：{{ status.error }}</p>
        <p v-if="status.resultCount" class="result">
          本次结果数：{{ status.resultCount }}
        </p>

        <div class="controls">
          <select v-model="selectedBookId" :disabled="active">
            <option :value="null" disabled>选择书籍…</option>
            <option v-for="book in bookStore.books" :key="book.id" :value="book.id">
              {{ book.title }}
            </option>
          </select>
          <button
            class="primary"
            type="button"
            :disabled="!canStart"
            @click="startAnalysis"
          >
            {{ starting ? '启动中…' : '开始全量分析' }}
          </button>
          <button
            v-if="active"
            type="button"
            :disabled="analysis.cancelling"
            @click="cancelAnalysis"
          >
            {{ analysis.cancelling ? '取消中…' : '取消分析' }}
          </button>
          <button
            v-if="canContinue"
            type="button"
            :disabled="starting"
            @click="continueAnalysis"
          >
            继续分析
          </button>
          <button v-if="status.bookId" type="button" @click="openBook">
            打开阅读
          </button>
        </div>

        <p class="hint">
          目标范围：{{ status.kind === 'reanalyze' ? '请求指定的对白段（按章节顺序传播）' : '全书（当前修订）' }}
          <template v-if="budget > 0"> · 单请求预算 {{ budget }} tokens</template>
        </p>
        <p class="hint">
          局部重分析入口在阅读页：右键段落可「重新分析此处」或使用页头的「重新分析本章」。
        </p>
      </section>

      <section class="card">
        <h2>书籍</h2>
        <div v-if="bookStore.books.length === 0" class="empty">
          书架为空，请先在「书架」导入 TXT。
        </div>
        <ul v-else class="book-list">
          <li v-for="book in bookStore.books" :key="book.id">
            <button class="link" type="button" @click="emit('open-book', book.id)">
              {{ book.title }}
            </button>
            <span class="revision">
              {{ book.revisionKind === 'canonical' ? '规范修订' : '旧修订' }}
            </span>
            <span class="analysis-chip" :class="book.analysisState ?? 'none'">
              {{ bookAnalysisLabel(book.analysisState) }}
            </span>
            <span v-if="book.sourceMissing" class="missing">原文件缺失</span>
            <span v-if="selectedBook && selectedBook.id === book.id" class="picked">
              已选择
            </span>
            <button
              class="pick"
              type="button"
              :disabled="active"
              @click="selectedBookId = book.id"
            >
              选为分析对象
            </button>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.tasks-page {
  max-width: 960px;
  margin: 0 auto;
  padding: 22px clamp(12px, 3vw, 26px) 48px;
}
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
h1 {
  font-size: 20px;
  margin: 0;
}
.card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  margin-bottom: 14px;
  background: var(--surface);
}
.card h2 {
  font-size: 15px;
  margin: 0 0 10px;
}
.status-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.phase {
  padding: 2px 10px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
}
.phase.info {
  color: var(--accent);
  background: var(--accent-soft);
}
.phase.success {
  color: var(--success);
  background: rgba(24, 160, 88, 0.14);
}
.phase.warning {
  color: var(--warning);
  background: rgba(208, 140, 48, 0.18);
}
.phase.error {
  color: var(--danger);
  background: rgba(208, 48, 80, 0.14);
}
.job,
.kind,
.book {
  font-size: 12px;
  color: var(--muted);
}
.detail {
  font-size: 13px;
  line-height: 1.7;
  color: var(--muted);
  margin: 10px 0;
}
.error-text {
  color: #d03050;
  font-size: 13px;
}
.result {
  font-size: 13px;
  color: #555;
}
.controls {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin: 12px 0 6px;
}
.controls button {
  padding: 5px 12px;
  cursor: pointer;
}
.controls .primary {
  font-weight: 600;
}
.controls select {
  padding: 5px 8px;
  width: min(100%, 220px);
}
.hint {
  font-size: 12px;
  color: var(--muted);
  margin: 4px 0;
}
.book-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.book-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid rgba(128, 128, 128, 0.15);
  font-size: 13px;
}
.book-list li:last-child {
  border-bottom: none;
}
.link {
  border: none;
  background: transparent;
  color: inherit;
  font-weight: 600;
  cursor: pointer;
  padding: 0;
  text-align: start;
  overflow-wrap: anywhere;
}
.revision,
.picked {
  font-size: 12px;
  color: var(--muted);
}
.analysis-chip {
  font-size: 12px;
  color: var(--muted);
}
.analysis-chip.running,
.analysis-chip.queued,
.analysis-chip.cancelling {
  color: #2080f0;
}
.analysis-chip.completed {
  color: #18a058;
}
.analysis-chip.partial,
.analysis-chip.cancelled {
  color: #a86a10;
}
.analysis-chip.failed,
.analysis-chip.interrupted {
  color: #d03050;
}
.picked {
  color: #18a058;
}
.missing {
  font-size: 12px;
  color: #d03050;
}
.pick {
  margin-left: auto;
  font-size: 12px;
  padding: 3px 8px;
  cursor: pointer;
}
.empty {
  font-size: 13px;
  color: var(--muted);
}
</style>
