<script setup lang="ts">
// 阅读页（三栏）：章节目录 | 阅读区 | 角色面板；控制条由 App 承载。
// 行为对照 Qt：单击章节停播换章、双击播放；正文点击定位 chunk；
// 右键「重新分析此处」重分析整段对白、「指定角色…」打开对话框；
// 离开/停播/换章时持久化位置。
import { computed, ref } from 'vue'
import { useAnalysisStore } from '../stores/analysis'
import { useBookStore } from '../stores/book'
import { usePlayerStore } from '../stores/player'
import CharacterPanel from '../components/CharacterPanel.vue'
import ChapterList from '../components/ChapterList.vue'
import ReaderView from '../components/ReaderView.vue'
import SpeakerAssignDialog from '../components/SpeakerAssignDialog.vue'
import Splitter from '../components/Splitter.vue'

const emit = defineEmits<{ (e: 'back'): void }>()

const bookStore = useBookStore()
const player = usePlayerStore()
const analysis = useAnalysisStore()

const assignSegment = ref<string | null>(null)

const chapters = computed(() => bookStore.chapters?.chapters ?? [])
const view = computed(() => bookStore.view)

function currentChunkIndex(): number {
  if (player.loaded && player.snapshot.bookId === bookStore.currentBookId) {
    return player.snapshot.chunkIndex
  }
  return 0
}

async function persistPosition(chapterIndex: number, chunkIndex: number) {
  await bookStore.savePosition(chapterIndex, chunkIndex).catch(() => undefined)
}

function onSelectChapter(index: number) {
  // 单击：停播 + 记录位置 + 加载章节视图（Qt 语义）
  void player.stop().catch(() => undefined)
  void bookStore.selectChapter(index).then(() => persistPosition(index, 0))
}

function onDoubleSelectChapter(index: number) {
  // 双击：加载并开播（进度经 ack chunk_started 持久化）
  void bookStore.selectChapter(index, true).then(() => {
    if (bookStore.currentBookId) {
      void player.play(bookStore.currentBookId, index)
    }
  })
}

function onSeekChunk(chunkIndex: number) {
  void player.seek(chunkIndex)
}

/** 段内全部对白 id（GUI 右键「重新分析此处」按整段对白重跑）。 */
function dialogueSegmentIdsOf(paraIndex: number): string[] {
  const viewData = view.value
  if (!viewData) return []
  const para = viewData.paragraphs.find((p) => p.paraIndex === paraIndex)
  if (!para) return []
  const ids: string[] = []
  let span = 0
  for (const seg of para.segments) {
    if (seg.kind === 'dialogue') {
      ids.push(`ch${viewData.chapterIndex}:p${paraIndex}:s${span}`)
      span++
    }
  }
  return ids
}

function onReanalyze(paraIndex: number) {
  const ids = dialogueSegmentIdsOf(paraIndex)
  if (ids.length === 0) return
  if (bookStore.currentBookId) {
    void analysis.reanalyze(bookStore.currentBookId, ids)
  }
}

function onAssignSegment(segmentId: string) {
  assignSegment.value = segmentId
}

async function onAssignConfirm(payload: {
  mode: 'character' | 'new' | 'clear'
  characterId?: number
  name?: string
}) {
  const segmentId = assignSegment.value
  assignSegment.value = null
  if (!segmentId) return
  await bookStore.assignSegmentSpeaker(
    segmentId,
    payload.mode,
    payload.characterId,
    payload.name,
  )
}

function currentSpeakerFor(): string | null {
  return null // 简化：对话框默认不预设当前角色
}

async function onBack() {
  const ch = bookStore.viewChapterIndex >= 0 ? bookStore.viewChapterIndex : 0
  await player.stop().catch(() => undefined)
  await persistPosition(ch, currentChunkIndex())
  bookStore.resetCurrent()
  emit('back')
}
</script>

<template>
  <div class="reader-page">
    <header class="reader-header">
      <button @click="onBack">← 返回书架</button>
      <span class="book-title">{{ bookStore.currentBook?.title }}</span>
      <span v-if="view" class="chapter-label">{{ view.title }}</span>
      <span v-if="player.bufferingIndex !== null" class="hint">合成中…</span>
    </header>
    <div v-if="!view" class="loading">加载中…</div>
    <Splitter v-else storage-key="reader" :left-width="180" :right-width="280">
      <template #left>
        <ChapterList
          :items="chapters"
          :current="bookStore.viewChapterIndex"
          @select="onSelectChapter"
          @dbl="onDoubleSelectChapter"
        />
      </template>
      <template #center>
        <ReaderView
          :view="view"
          @seek-chunk="onSeekChunk"
          @reanalyze="onReanalyze"
          @assign-segment="onAssignSegment"
        />
      </template>
      <template #right>
        <CharacterPanel :characters="bookStore.characters" />
      </template>
    </Splitter>

    <SpeakerAssignDialog
      v-if="assignSegment"
      :characters="bookStore.characters"
      :current-speaker="currentSpeakerFor()"
      @confirm="onAssignConfirm"
      @cancel="assignSegment = null"
    />
  </div>
</template>

<style scoped>
.reader-page {
  height: 100vh;
  display: flex;
  flex-direction: column;
}
.reader-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 14px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.25);
}
.book-title {
  font-weight: 700;
}
.chapter-label {
  color: #555;
  font-size: 13px;
}
.hint {
  color: #d08c30;
  font-size: 13px;
  margin-left: auto;
}
.loading {
  flex: 1;
  display: grid;
  place-items: center;
  color: #999;
}
.reader-page :deep(.splitter) {
  flex: 1;
}
</style>
