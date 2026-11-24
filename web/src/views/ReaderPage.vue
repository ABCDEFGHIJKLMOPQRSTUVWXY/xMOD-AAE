<script setup lang="ts">
// 阅读页（三栏）：章节目录 | 阅读区 | 角色面板；控制条由 App 承载。
// 行为对照 Qt：单击章节停播换章、双击播放；正文点击定位 chunk；
// 右键「重新分析此处」重分析整段对白、「指定角色…」打开对话框；
// 离开/停播/换章时持久化位置。
import { computed, ref, watch } from 'vue'
import { describeError } from '../app/errors'
import type { ErrorInfo } from '../app/errors'
import type { ChapterView } from '../api/types'
import { chunkForSegment, formatSegmentId, locateInView, parseSegmentId } from '../reader/segment'
import type { ParagraphRange, SegmentLocator } from '../reader/segment'
import { useAnalysisStore } from '../stores/analysis'
import { useBookStore } from '../stores/book'
import { usePlayerStore } from '../stores/player'
import { useUiStore } from '../stores/ui'
import CharacterPanel from '../components/CharacterPanel.vue'
import StateView from '../components/StateView.vue'
import ChapterList from '../components/ChapterList.vue'
import ReaderView from '../components/ReaderView.vue'
import SpeakerAssignDialog from '../components/SpeakerAssignDialog.vue'
import Splitter from '../components/Splitter.vue'

const emit = defineEmits<{ (e: 'back'): void }>()

const bookStore = useBookStore()
const player = usePlayerStore()
const analysis = useAnalysisStore()
const ui = useUiStore()

const assignSegment = ref<string | null>(null)
const chapterError = ref<ErrorInfo | null>(null)

// ── P4-05 定位与来源 ────────────────────────────────────────────
const locateText = ref('')
const located = ref<ParagraphRange | null>(null)
const locatedRevisionId = ref<string | null>(null)
const resume = ref<ParagraphRange | null>(null)
const resumeChunkIndex = ref<number | null>(null)
const pendingLocate = ref<{ locator: SegmentLocator; revisionId: string | null } | null>(null)

const chapters = computed(() => bookStore.chapters?.chapters ?? [])
const view = computed(() => bookStore.view)
const currentBook = computed(() => bookStore.currentBook)

function clearLocated(): void {
  located.value = null
  locatedRevisionId.value = null
}

/** 上次阅读位置：只对「保存进度所在章」显示，切到别的章不误标。 */
function applyResume(chapterView: ChapterView | null): void {
  const book = currentBook.value
  if (!chapterView || !book || chapterView.chapterIndex !== book.chapterIndex) {
    resume.value = null
    resumeChunkIndex.value = null
    return
  }
  const chunk = chapterView.chunks[book.chunkIndex]
  if (!chunk) {
    resume.value = null
    resumeChunkIndex.value = null
    return
  }
  resume.value = { paraIndex: chunk.paraIndex, start: chunk.start, end: chunk.end }
  resumeChunkIndex.value = chunk.index
}

function applyPendingLocate(): void {
  const request = pendingLocate.value
  const chapterView = bookStore.view
  if (!request || !chapterView) return
  pendingLocate.value = null
  // 片段 ID 只在同一修订内有效：修订变了就作废旧定位，绝不套到新正文上。
  if (request.revisionId && chapterView.revisionId !== request.revisionId) {
    clearLocated()
    ui.notify('warning', '修订已变化，旧片段定位已取消')
    return
  }
  const range = locateInView(chapterView, request.locator)
  if (!range) {
    clearLocated()
    ui.notify('warning', `片段不在当前修订：${formatSegmentId(request.locator)}`)
    return
  }
  located.value = range
  locatedRevisionId.value = chapterView.revisionId
  const chunk = chunkForSegment(chapterView, request.locator)
  if (chunk) {
    ui.notify('info', `已定位到第 ${chunk.index + 1} 句（段落 ${range.paraIndex + 1}）`)
  }
}

async function locateSegment(): Promise<void> {
  const locator = parseSegmentId(locateText.value)
  if (!locator) {
    ui.notify('warning', '片段 ID 形如 ch0:p3:s1（章节:段落:第几个对白）')
    return
  }
  const revisionId =
    bookStore.view?.revisionId ?? currentBook.value?.revisionId ?? null
  pendingLocate.value = { locator, revisionId }
  try {
    if (!bookStore.view || bookStore.viewChapterIndex !== locator.chapterIndex) {
      await bookStore.selectChapter(locator.chapterIndex, true)
    }
    applyPendingLocate()
  } catch (error) {
    pendingLocate.value = null
    ui.reportError(error, '定位片段失败')
  }
}

watch(
  () => bookStore.view,
  (chapterView) => {
    if (!chapterView) return
    if (
      located.value &&
      locatedRevisionId.value &&
      chapterView.revisionId !== locatedRevisionId.value
    ) {
      clearLocated()
      ui.notify('warning', '修订已变化，已清除旧片段定位')
    }
    applyPendingLocate()
    applyResume(chapterView)
  },
  { immediate: true },
)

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
  // 单击：停播 + 记录位置 + 加载章节视图（Qt 语义）；失败不静默。
  chapterError.value = null
  clearLocated()
  void player.stop().catch(() => undefined)
  void bookStore
    .selectChapter(index)
    .then(() => persistPosition(index, 0))
    .catch((error) => {
      chapterError.value = describeError(error)
      ui.reportError(error, '加载章节失败')
    })
}

function onDoubleSelectChapter(index: number) {
  // 双击：加载并开播（进度经 ack chunk_started 持久化）
  clearLocated()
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

/** 全章对白 id（P4-04 局部分析入口：只重跑本章对白，不重跑全书）。 */
function chapterDialogueSegmentIds(): string[] {
  const viewData = view.value
  if (!viewData) return []
  const ids: string[] = []
  for (const para of viewData.paragraphs) {
    let span = 0
    for (const seg of para.segments) {
      if (seg.kind === 'dialogue') {
        ids.push(`ch${viewData.chapterIndex}:p${para.paraIndex}:s${span}`)
        span++
      }
    }
  }
  return ids
}

function onReanalyzeChapter() {
  const ids = chapterDialogueSegmentIds()
  if (ids.length === 0 || !bookStore.currentBookId) {
    ui.notify('info', '本章没有可重新分析的对白')
    return
  }
  void analysis
    .reanalyze(bookStore.currentBookId, ids)
    .then(() => ui.notify('info', `已提交本章重分析：${ids.length} 段对白`))
    .catch((error) => ui.reportError(error, '提交重分析失败'))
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
      <span v-if="view" class="revision-chip">
        {{ view.revisionKind === 'canonical' ? '规范修订' : '旧修订' }}
      </span>
      <span class="spacer" />
      <span class="locate-box">
        <input
          v-model="locateText"
          class="locate-input"
          placeholder="定位片段 ch0:p3:s1"
          title="按片段 ID 精确定位（章节:段落:第几个对白）"
          @keyup.enter="locateSegment"
        />
        <button type="button" class="locate-button" @click="locateSegment">定位</button>
      </span>
      <span
        v-if="resumeChunkIndex !== null && view && currentBook && view.chapterIndex === currentBook.chapterIndex"
        class="resume-hint"
      >
        上次读到第 {{ resumeChunkIndex + 1 }} 句
      </span>
      <button
        v-if="view"
        class="reanalyze-chapter"
        type="button"
        :disabled="analysis.running"
        title="只重跑本章对白，不重跑全书"
        @click="onReanalyzeChapter"
      >
        {{ analysis.running ? '分析进行中…' : '重新分析本章' }}
      </button>
      <span v-if="player.bufferingIndex !== null" class="hint">合成中…</span>
    </header>
    <StateView
      v-if="chapterError"
      phase="error"
      :error="chapterError"
      @retry="onSelectChapter(bookStore.viewChapterIndex)"
    />
    <div v-else-if="!view" class="loading">加载中…</div>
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
          :located="located"
          :resume="resume"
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
.revision-chip {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 9px;
  color: #2080f0;
  background: rgba(32, 128, 240, 0.12);
}
.spacer {
  flex: 1;
}
.locate-box {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.locate-input {
  width: 150px;
  font-size: 12px;
  padding: 3px 6px;
}
.locate-button {
  font-size: 12px;
  padding: 3px 8px;
  cursor: pointer;
}
.resume-hint {
  font-size: 12px;
  color: #a86a10;
}
.reanalyze-chapter {
  font-size: 12px;
  padding: 3px 10px;
  cursor: pointer;
}
.hint {
  color: #d08c30;
  font-size: 13px;
  margin-left: 8px;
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
