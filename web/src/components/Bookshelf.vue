<script setup lang="ts">
// 书架页：书籍列表 + 导入 + 返回入口。
import { computed, onMounted, ref } from 'vue'
import { useBookStore } from '../stores/book'
import { usePlayerStore } from '../stores/player'

const emit = defineEmits<{ (e: 'open', bookId: string): void }>()

const bookStore = useBookStore()
const player = usePlayerStore()
const fileInput = ref<HTMLInputElement | null>(null)
const importing = ref(false)
const message = ref('')

const list = computed(() => bookStore.books)

onMounted(() => {
  void bookStore.loadBooks(true)
})

function pickFile() {
  fileInput.value?.click()
}

async function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  message.value = ''
  try {
    const book = await bookStore.importBook(file)
    message.value = `已导入：${book.title}`
  } catch (err) {
    message.value = err instanceof Error ? err.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function openBook(bookId: string) {
  await bookStore.openBook(bookId)
  if (bookStore.currentBookId === bookId) emit('open', bookId)
}

async function removeBook(bookId: string) {
  await bookStore.removeBook(bookId)
  await player.stop().catch(() => undefined)
}
</script>

<template>
  <div class="bookshelf">
    <header>
      <h1>xMOD-AAE 有声书阅读器</h1>
      <button class="import" :disabled="importing" @click="pickFile">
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
    <p v-if="message" class="message">{{ message }}</p>
    <div class="grid">
      <div v-for="book in list" :key="book.id" class="card" @click="openBook(book.id)">
        <div class="title">{{ book.title }}</div>
        <div class="meta">
          第 {{ book.chapterIndex + 1 }} 章 ·
          {{ book.filepath.split(/[\\/]/).pop() }}
        </div>
        <button class="delete" title="删除书籍" @click.stop="removeBook(book.id)">
          删除
        </button>
      </div>
      <div v-if="!bookStore.loading && list.length === 0" class="empty">
        书架为空 — 点击「导入书籍…」开始
      </div>
    </div>
  </div>
</template>

<style scoped>
.bookshelf {
  max-width: 880px;
  margin: 0 auto;
  padding: 24px;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
h1 {
  font-size: 20px;
  margin: 0;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 14px;
  margin-top: 20px;
}
.card {
  border: 1px solid rgba(128, 128, 128, 0.35);
  border-radius: 8px;
  padding: 12px;
  cursor: pointer;
  position: relative;
}
.card:hover {
  border-color: #18a058;
}
.title {
  font-size: 15px;
  font-weight: 600;
  margin-bottom: 6px;
}
.meta {
  font-size: 12px;
  color: #888;
}
.delete {
  position: absolute;
  top: 8px;
  right: 8px;
  font-size: 12px;
  padding: 2px 6px;
  cursor: pointer;
}
.empty {
  grid-column: 1 / -1;
  color: #999;
  text-align: center;
  padding: 40px 0;
}
.message {
  color: #18a058;
  font-size: 13px;
}
</style>
