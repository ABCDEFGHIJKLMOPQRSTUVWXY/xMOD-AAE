<script setup lang="ts">
// 书架页（P4-03）：列表 + 导入 + 删除 + 阅读/分析状态。
//
// 状态口径：
// - revisionKind 区分「规范修订（按章读取）」与「旧修订」（旧结果兜底）；
// - analysisState 区分「未分析」「分析中」「分析失败」「部分完成」；
// - sourceMissing 明示原 TXT 丢失（规范修订仍可读，但不该静默）；
// - 删除冲突（409：该书正在分析）按 warning 呈现，不假装成功。
import { onMounted, ref } from 'vue'
import { useAsyncData } from '../app/async'
import { bookAnalysisLabel, bookAnalysisTone } from '../app/analysisPhases'
import { describeError } from '../app/errors'
import type { Book } from '../api/types'
import StateView from './StateView.vue'
import { useBookStore } from '../stores/book'
import { usePlayerStore } from '../stores/player'
import { useUiStore } from '../stores/ui'

const emit = defineEmits<{ (e: 'open', bookId: string): void }>()

const bookStore = useBookStore()
const player = usePlayerStore()
const ui = useUiStore()

const fileInput = ref<HTMLInputElement | null>(null)
const importing = ref(false)
const deletingId = ref<string | null>(null)

const books = useAsyncData<Book[]>(
  async () => {
    await bookStore.loadBooks(true)
    return bookStore.books
  },
  { isEmpty: (rows) => rows.length === 0 },
)

onMounted(() => {
  void books.load()
})

function pickFile(): void {
  fileInput.value?.click()
}

async function onFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!/\.txt$/i.test(file.name)) {
    ui.notify('warning', '仅支持 .txt 文本文件')
    return
  }
  if (file.size === 0) {
    ui.notify('warning', '文件为空，无法导入')
    return
  }
  const title = file.name.replace(/\.txt$/i, '')
  if (bookStore.books.some((book) => book.title === title)) {
    const proceed = window.confirm(
      `书架中已有同名书籍《${title}》。仍要导入一份新的副本吗？`,
    )
    if (!proceed) return
  }
  importing.value = true
  try {
    const book = await bookStore.importBook(file)
    ui.notify('success', `已导入《${book.title}》`)
    await books.load()
  } catch (error) {
    const info = describeError(error)
    // 编码/空文件等属于请求不合法：直接告诉用户原因，不弹「内部错误」。
    if (info.kind === 'invalid') ui.notify('warning', info.message)
    else ui.reportError(error, '导入失败')
  } finally {
    importing.value = false
  }
}

async function removeBook(book: Book): Promise<void> {
  const proceed = window.confirm(
    `删除《${book.title}》？书籍文件与阅读记录会被删除；正在分析的书需要先取消分析。`,
  )
  if (!proceed) return
  deletingId.value = book.id
  try {
    await bookStore.removeBook(book.id)
    if (player.snapshot.bookId === book.id) await player.stop()
    ui.notify('success', `已删除《${book.title}》`)
    await books.load()
  } catch (error) {
    const info = describeError(error)
    if (info.kind === 'conflict') ui.notify('warning', info.message)
    else ui.reportError(error, '删除失败')
  } finally {
    deletingId.value = null
  }
}

function positionLabel(book: Book): string {
  return `第 ${book.chapterIndex + 1} 章`
}

function fileName(path: string): string {
  const parts = path.split(/[\\/]/)
  return parts[parts.length - 1] || path
}
</script>

<template>
  <div class="bookshelf">
    <header class="page-header">
      <div>
        <h1>书架</h1>
        <p class="subtitle">导入 TXT 后可阅读、分析与播放；编码与空文件错误会直接提示。</p>
      </div>
      <button class="primary" type="button" :disabled="importing" @click="pickFile">
        {{ importing ? '导入中…' : '导入书籍…' }}
      </button>
      <input
        ref="fileInput"
        type="file"
        accept=".txt,text/plain"
        hidden
        @change="onFileChange"
      />
    </header>

    <StateView
      v-if="books.snapshot.value.phase !== 'ready'"
      :phase="books.snapshot.value.phase"
      :error="books.snapshot.value.error"
      loading-text="正在读取书架…"
      empty-text="书架为空 — 点击「导入书籍…」开始"
      @retry="books.load"
    />

    <div v-else class="grid">
      <article
        v-for="book in books.snapshot.value.data"
        :key="book.id"
        class="card"
        @click="emit('open', book.id)"
      >
        <div class="card-head">
          <span class="title">{{ book.title }}</span>
          <button
            class="delete"
            type="button"
            :disabled="deletingId === book.id"
            title="删除书籍"
            @click.stop="removeBook(book)"
          >
            {{ deletingId === book.id ? '删除中…' : '删除' }}
          </button>
        </div>
        <div class="meta">
          {{ positionLabel(book) }} · {{ fileName(book.filepath) }}
        </div>
        <div class="chips">
          <span class="chip revision">
            {{ book.revisionKind === 'canonical' ? '规范修订' : '旧修订' }}
          </span>
          <span class="chip analysis" :class="bookAnalysisTone(book.analysisState)">
            {{ bookAnalysisLabel(book.analysisState) }}
          </span>
          <span v-if="book.sourceMissing" class="chip missing" title="原 TXT 已不在磁盘上">
            原文件缺失
          </span>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.bookshelf {
  max-width: 960px;
  margin: 0 auto;
  padding: 22px clamp(12px, 3vw, 26px) 48px;
}
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px;
}
h1 {
  font-size: 20px;
  margin: 0 0 4px;
}
.subtitle {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
}
.primary {
  font-weight: 600;
  padding: 6px 16px;
  cursor: pointer;
  flex: none;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(240px, 100%), 1fr));
  gap: 14px;
  margin-top: 18px;
}
.card {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  padding: 15px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.card:hover {
  border-color: var(--accent);
}
.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.title {
  font-size: 15px;
  font-weight: 600;
  word-break: break-word;
}
.delete {
  flex: none;
  font-size: 12px;
  padding: 2px 8px;
  cursor: pointer;
}
.meta {
  font-size: 12px;
  color: var(--muted);
  word-break: break-all;
}
.chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.chip {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 9px;
  background: rgba(128, 128, 128, 0.14);
  color: #666;
}
.chip.revision {
  background: var(--accent-soft);
  color: var(--accent);
}
.chip.analysis.info {
  color: var(--accent);
  background: var(--accent-soft);
}
.chip.analysis.success {
  color: var(--success);
  background: rgba(24, 160, 88, 0.14);
}
.chip.analysis.warning {
  color: var(--warning);
  background: rgba(208, 140, 48, 0.18);
}
.chip.analysis.error {
  color: var(--danger);
  background: rgba(208, 48, 80, 0.14);
}
.chip.analysis.none {
  color: var(--muted);
}
.chip.missing {
  color: var(--danger);
  background: rgba(208, 48, 80, 0.12);
}
</style>
