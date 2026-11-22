<script setup lang="ts">
import { NConfigProvider, NMessageProvider, zhCN, dateZhCN } from 'naive-ui'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { openEventStream } from './api/sse'
import { useAnalysisStore } from './stores/analysis'
import { useBookStore } from './stores/book'
import { usePlayerStore } from './stores/player'
import Bookshelf from './components/Bookshelf.vue'
import ControlBar from './components/ControlBar.vue'
import ReaderPage from './views/ReaderPage.vue'

const view = ref<'shelf' | 'reader'>('shelf')
const player = usePlayerStore()
const bookStore = useBookStore()
const analysis = useAnalysisStore()
let closeStream: (() => void) | null = null

onMounted(() => {
  const handle = openEventStream(
    {
      state_changed: (d) => player.applyEvent('state_changed', d as never),
      chunk_changed: (d) => player.applyEvent('chunk_changed', d as never),
      progress_updated: (d) => player.applyEvent('progress_updated', d as never),
      play: (d) => player.applyEvent('play', d as never),
      buffering: (d) => player.applyEvent('buffering', d as never),
      pause: (d) => player.applyEvent('pause', d as never),
      resume: (d) => player.applyEvent('resume', d as never),
      stop: (d) => player.applyEvent('stop', d as never),
      playback_finished: (d) => player.applyEvent('playback_finished', d as never),
      playback_error: (d) => player.applyEvent('playback_error', d as never),
      analysis_status: (d) => analysis.onStatusEvent(d as never),
      characters_updated: async () => {
        if (bookStore.currentBookId) await bookStore.loadCharacters()
      },
      chapters_changed: async () => {
        // 归属/音色变化：刷新当前章节视图
        if (bookStore.currentBookId && bookStore.viewChapterIndex >= 0) {
          await bookStore.selectChapter(bookStore.viewChapterIndex, true)
        }
      },
    },
    () => {
      player.onReconnected()
      void analysis.refresh()
    },
  )
  closeStream = handle.close
})

onBeforeUnmount(() => {
  closeStream?.()
  analysis.stopPolling()
})

function openBook(bookId: string) {
  view.value = 'reader'
  if (bookStore.currentBookId === bookId) {
    void bookStore.selectChapter(bookStore.viewChapterIndex, true)
  }
}
</script>

<template>
  <NConfigProvider :locale="zhCN" :date-locale="dateZhCN">
    <NMessageProvider>
      <div class="app">
        <Bookshelf v-if="view === 'shelf'" @open="openBook" />
        <template v-else>
          <div class="reader-area">
            <ReaderPage @back="view = 'shelf'" />
            <ControlBar />
          </div>
        </template>
      </div>
    </NMessageProvider>
  </NConfigProvider>
</template>

<style>
:root {
  color-scheme: light dark;
}

body {
  margin: 0;
  font-family: 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif;
}

.app {
  height: 100vh;
}

.reader-area {
  display: flex;
  flex-direction: column;
  height: 100%;
}
</style>
