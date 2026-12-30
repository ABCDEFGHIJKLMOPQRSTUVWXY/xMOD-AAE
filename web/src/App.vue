<script setup lang="ts">
// 应用外壳（P4-01）：页签导航 + 统一通知 + SSE 事件路由。
//
// 分工：
// - 页面自己管理局部异步状态（StateView），失败不静默；
// - 跨页面/后台结果走 ui 通知；
// - SSE 只在这里建立一条连接，事件经 app/events 过滤后分发到各 store；
// - 实时连接断开时降级为轮询，恢复后立即停止轮询并拉快照对齐。
import { NConfigProvider, NMessageProvider, zhCN, dateZhCN } from 'naive-ui'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import type { EventHandlers } from './api/sse'
import { openEventStream } from './api/sse'
import type { EventPayloadMap, EventName, PlaybackSnapshot } from './api/types'
import { routeEvent } from './app/events'
import type { RouterTargets } from './app/events'
import { activeNavKey, buildHash, parseHash } from './app/navigation'
import type { AppView, NavItem } from './app/navigation'
import AppNav from './components/AppNav.vue'
import Bookshelf from './components/Bookshelf.vue'
import ControlBar from './components/ControlBar.vue'
import NoticeList from './components/NoticeList.vue'
import { useAnalysisStore } from './stores/analysis'
import { useBookStore } from './stores/book'
import type { PlaybackEventName } from './stores/player'
import { usePlayerStore } from './stores/player'
import { useSettingsStore } from './stores/settings'
import { useUiStore } from './stores/ui'
import ReaderPage from './views/ReaderPage.vue'
import SettingsPage from './views/SettingsPage.vue'
import StudioPage from './views/StudioPage.vue'
import TasksPage from './views/TasksPage.vue'

const ui = useUiStore()
const player = usePlayerStore()
const bookStore = useBookStore()
const analysis = useAnalysisStore()
const settings = useSettingsStore()

const location = ref(parseHash(window.location.hash))
const navKey = computed<NavItem['key']>(() => activeNavKey(location.value.view))
const inReader = computed(() => location.value.view === 'reader')

function syncHash(): void {
  const hash = buildHash(location.value.view, location.value.bookId)
  if (window.location.hash !== hash) {
    window.history.replaceState({}, '', hash)
  }
}

function navigate(view: AppView, bookId: string | null = null): void {
  if (view === 'reader' && !bookId) return
  if (location.value.view === 'reader' && view !== 'reader') {
    void player.stop()
    bookStore.resetCurrent()
  }
  location.value = { view, bookId: view === 'reader' ? bookId : null }
  syncHash()
}

async function openBook(bookId: string): Promise<void> {
  try {
    await bookStore.openBook(bookId)
    navigate('reader', bookId)
  } catch (error) {
    ui.reportError(error, '打开书籍失败')
  }
}

function onNav(key: NavItem['key']): void {
  navigate(key)
}

function onReaderBack(): void {
  navigate('shelf')
}

// ── SSE 路由（P4-01）─────────────────────────────────────────────
const targets: RouterTargets = {
  player: {
    get snapshot(): PlaybackSnapshot {
      return player.snapshot
    },
    applyEvent: <K extends PlaybackEventName>(
      event: K,
      data: EventPayloadMap[K],
    ): void => player.applyEvent(event, data),
    refreshState: (): void => {
      void player.refreshState()
    },
  },
  analysis: {
    get status() {
      return analysis.status
    },
    applyStatus: (event) => analysis.applyStatus(event),
    applyProgress: (event) => analysis.applyProgress(event),
    applyDone: (event) => analysis.applyDone(event),
  },
  book: {
    get currentBookId(): string | null {
      return bookStore.currentBookId
    },
    onCharactersUpdated: (bookId: string): void => {
      void bookStore.loadCharacters(bookId).catch((error) => {
        ui.reportError(error, '刷新角色失败')
      })
      if (bookStore.viewChapterIndex >= 0) {
        void bookStore
          .selectChapter(bookStore.viewChapterIndex, true)
          .catch((error) => {
            ui.reportError(error, '刷新章节失败')
          })
      }
    },
    onChaptersChanged: (bookId: string, chapterIndex: number | null): void => {
      if (bookStore.currentBookId !== bookId) return
      const target = chapterIndex ?? bookStore.viewChapterIndex
      if (target >= 0) {
        void bookStore.selectChapter(target, true).catch((error) => {
          ui.reportError(error, '刷新章节失败')
        })
      }
    },
    onChapterFinished: (): void => {
      // 下一章由 chapters_changed 的 chapterIndex 跟随，避免两处各跳一次。
    },
  },
  settings: {
    markStale: (): void => settings.markStale(),
  },
  ui: {
    notify: (level, message): void => ui.notify(level, message),
  },
}

const dispatch =
  (name: EventName) =>
  (data: unknown): void => {
    routeEvent(name, data, targets)
  }

const handlers: EventHandlers = {
  play: dispatch('play'),
  buffering: dispatch('buffering'),
  ready: dispatch('ready'),
  pause: dispatch('pause'),
  resume: dispatch('resume'),
  stop: dispatch('stop'),
  playback_finished: dispatch('playback_finished'),
  chapter_finished: dispatch('chapter_finished'),
  chunk_changed: dispatch('chunk_changed'),
  progress_updated: dispatch('progress_updated'),
  state_changed: dispatch('state_changed'),
  playback_error: dispatch('playback_error'),
  analysis_progress: dispatch('analysis_progress'),
  analysis_status: dispatch('analysis_status'),
  analysis_done: dispatch('analysis_done'),
  characters_updated: dispatch('characters_updated'),
  chapters_changed: dispatch('chapters_changed'),
  settings_changed: dispatch('settings_changed'),
  playback_plan_invalidated: dispatch('playback_plan_invalidated'),
}

let closeStream: (() => void) | null = null

function startStream(): void {
  closeStream?.()
  const handle = openEventStream(handlers, {
    onOpen: (): void => {
      ui.setSseConnected(true)
      analysis.stopPolling()
      player.onReconnected()
      void analysis.refresh()
    },
    onError: (): void => {
      ui.setSseConnected(false)
      analysis.fallbackToPolling()
    },
  })
  closeStream = handle.close
}

function onOnline(): void {
  ui.setOnline(true)
  startStream()
}

function onOffline(): void {
  ui.setOnline(false)
}

function onHashChange(): void {
  const next = parseHash(window.location.hash)
  if (next.view === location.value.view && next.bookId === location.value.bookId) {
    return
  }
  location.value = next
  if (next.view === 'reader' && next.bookId && bookStore.currentBookId !== next.bookId) {
    void bookStore.openBook(next.bookId).catch((error) => {
      ui.reportError(error, '打开书籍失败')
      navigate('shelf')
    })
  }
}

onMounted(() => {
  startStream()
  window.addEventListener('online', onOnline)
  window.addEventListener('offline', onOffline)
  window.addEventListener('hashchange', onHashChange)
  void analysis.refresh()
  // 刷新直接落在阅读页：按 hash 恢复书籍（失败回书架，不静默）。
  if (location.value.view === 'reader' && location.value.bookId) {
    const bookId = location.value.bookId
    void bookStore.openBook(bookId).catch((error) => {
      ui.reportError(error, '打开书籍失败')
      navigate('shelf')
    })
  }
})

onBeforeUnmount(() => {
  closeStream?.()
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
  window.removeEventListener('hashchange', onHashChange)
  analysis.stopPolling()
})
</script>

<template>
  <NConfigProvider :locale="zhCN" :date-locale="dateZhCN">
    <NMessageProvider>
      <div class="app">
        <AppNav
          :active="navKey"
          :sse-connected="ui.sseConnected"
          @navigate="onNav"
        />
        <div v-if="!ui.online" class="offline-banner">
          网络已断开：正在阅读的章节与已缓存音频仍可播放
        </div>
        <NoticeList />
        <main class="main">
          <Bookshelf
            v-if="location.view === 'shelf'"
            @open="openBook"
          />
          <TasksPage
            v-else-if="location.view === 'tasks'"
            @open-book="openBook"
          />
          <SettingsPage v-else-if="location.view === 'settings'" />
          <StudioPage v-else-if="location.view === 'studio'" />
          <div v-else-if="inReader" class="reader-area">
            <ReaderPage @back="onReaderBack" />
            <ControlBar />
          </div>
        </main>
      </div>
    </NMessageProvider>
  </NConfigProvider>
</template>

<style>
:root {
  color-scheme: light;
  --app-bg: #edf1f6;
  --surface: #fff;
  --surface-soft: #f5f7fa;
  --text: #192637;
  --muted: #4b5d72;
  --border: #d3dce7;
  --accent: #2257ab;
  --accent-soft: #e8f0fd;
  --success: #126748;
  --warning: #80500e;
  --danger: #a1263b;
}

*, *::before, *::after {
  box-sizing: border-box;
}

body {
  margin: 0;
  color: var(--text);
  background: var(--app-bg);
  font-family: Inter, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif;
}

button, input, select, textarea {
  font: inherit;
  color: inherit;
}

button, select, input:not([type='range'], [type='checkbox'], [type='radio']), textarea {
  border: 1px solid var(--border);
  border-radius: 6px;
  background-color: var(--surface);
}

button:not(:disabled) { cursor: pointer; }
button:not(:disabled):hover { border-color: var(--accent); }
button:disabled { opacity: 0.55; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }

.page-header button {
  min-height: 34px;
}

.app {
  height: 100dvh;
  display: flex;
  flex-direction: column;
}

.main {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.reader-area {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}

.offline-banner {
  padding: 6px 12px;
  font-size: 13px;
  color: #7a4b00;
  background: rgba(208, 140, 48, 0.18);
  border-bottom: 1px solid rgba(208, 140, 48, 0.35);
}
</style>
