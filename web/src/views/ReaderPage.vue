<script setup lang="ts">
// 阅读页（三栏）：章节目录 | 阅读区 | 角色面板；控制条由 App 承载。
// 行为对照 Qt：单击章节停播换章、双击播放；正文点击定位 chunk；
// 右键「重新分析此处」重分析整段对白、「指定角色…」打开对话框；
// 离开/停播/换章时持久化位置。
import { computed, onMounted, ref, watch } from 'vue'
import { describeError } from '../app/errors'
import type { ErrorInfo } from '../app/errors'
import { withToken } from '../api/client'
import type { ChapterView, Character, MappingPendingItem } from '../api/types'
import { chunkForSegment, formatSegmentId, locateInView, parseSegmentId } from '../reader/segment'
import type { ParagraphRange, SegmentLocator } from '../reader/segment'
import { useAnalysisStore } from '../stores/analysis'
import { useBookStore } from '../stores/book'
import { usePlayerStore } from '../stores/player'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'
import CharacterEditDialog from '../components/CharacterEditDialog.vue'
import CharacterPanel from '../components/CharacterPanel.vue'
import MappingPendingPanel from '../components/MappingPendingPanel.vue'
import StateView from '../components/StateView.vue'
import ChapterList from '../components/ChapterList.vue'
import ReaderView from '../components/ReaderView.vue'
import SpeakerAssignDialog from '../components/SpeakerAssignDialog.vue'
import Splitter from '../components/Splitter.vue'

const emit = defineEmits<{ (e: 'back'): void }>()

const bookStore = useBookStore()
const player = usePlayerStore()
const analysis = useAnalysisStore()
const settings = useSettingsStore()
const ui = useUiStore()
let previewEl: HTMLAudioElement | null = null

const assignSegment = ref<string | null>(null)
const chapterError = ref<ErrorInfo | null>(null)

// ── P4-05 定位与来源 ────────────────────────────────────────────
const locateText = ref('')
const editingCharacter = ref<Character | null>(null)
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
  () => `${bookStore.view?.revisionId ?? ''}:${bookStore.view?.chapterIndex ?? -1}`,
  () => {
    void ensurePlaybackLoaded().catch(() => undefined)
  },
  { immediate: true },
)

// 播放中（包含暂停）跟随服务端的当前章；用户单击章节会先停播，所以不会互相打架。
watch(
  () => [
    player.snapshot.loaded,
    player.snapshot.playing,
    player.snapshot.bookId,
    player.snapshot.chapterIndex,
  ],
  () => {
    const snapshot = player.snapshot
    if (!snapshot.loaded || !snapshot.playing) return
    if (snapshot.bookId !== bookStore.currentBookId) return
    if (snapshot.chapterIndex === bookStore.viewChapterIndex) return
    void bookStore.selectChapter(snapshot.chapterIndex, true).catch(() => undefined)
  },
  { immediate: true },
)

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

/** 确保播放会话装载在当前书/章（只装载，不自动出声），控制条与点击定位才有意义。 */
async function ensurePlaybackLoaded(): Promise<void> {
  const chapterView = view.value
  const bookId = bookStore.currentBookId
  if (!chapterView || !bookId) return
  // 非活动标签页不认领控制权：装载会 409，且观察端不应抢走播放。
  if (player.observing) return
  const snapshot = player.snapshot
  if (snapshot.loaded && snapshot.bookId === bookId) {
    // 正在播放/暂停中：保留会话原章，让阅读视图跟随服务端章节，绝不重载覆盖。
    if (snapshot.playing) return
    if (snapshot.chapterIndex === chapterView.chapterIndex) return
  }
  await player.load(bookId, chapterView.chapterIndex)
}

async function onSeekChunk(chunkIndex: number) {
  await ensurePlaybackLoaded()
  await player.seek(chunkIndex)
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

// ── P4-06 角色与人工纠错 ────────────────────────────────────────
function onRenameCharacter(character: Character): void {
  editingCharacter.value = character
}

function onEditCharacterVoice(character: Character): void {
  editingCharacter.value = character
}

async function onSaveCharacter(payload: {
  name: string
  driver: string
  voiceId: string
}): Promise<void> {
  const character = editingCharacter.value
  if (!character) return
  editingCharacter.value = null
  try {
    let updated = character
    if (payload.name !== character.name) {
      updated = await bookStore.renameCharacter(character.id, payload.name)
    }
    if (
      payload.voiceId &&
      (payload.voiceId !== updated.voice_id || payload.driver !== updated.driver)
    ) {
      await bookStore.updateCharacterVoice(updated.id, payload.driver, payload.voiceId)
    }
    ui.notify('success', `已更新角色：${payload.name}`)
  } catch (error) {
    ui.reportError(error, '保存角色失败')
  }
}

async function onPreviewCharacter(character: Character): Promise<void> {
  if (!character.voice_id) {
    ui.notify('warning', '该角色还没有音色')
    return
  }
  try {
    const result = await settings.previewVoice({
      text: `这是${character.name}的试听。`,
      voiceId: character.voice_id,
      driver: character.driver || undefined,
    })
    if (previewEl) previewEl.pause()
    previewEl = new Audio(withToken(result.url))
    await previewEl.play()
    ui.notify('success', `试听：${character.name}（${result.format}）`)
  } catch (error) {
    ui.reportError(error, '试听失败')
  }
}

async function onAutoAssign(): Promise<void> {
  try {
    const result = await bookStore.autoAssignCharacters()
    if (result.assigned.length > 0) {
      ui.notify('success', `已自动配音 ${result.assigned.length} 个角色（只填空白）`)
    } else {
      ui.notify('info', '所有角色都已有音色，未做改动')
    }
  } catch (error) {
    ui.reportError(error, '自动配音失败')
  }
}

function pendingSegmentId(item: MappingPendingItem): string | null {
  if (
    item.kind !== 'segment' ||
    item.chapterIndex == null ||
    item.paraIndex == null ||
    item.spanIndex == null
  ) {
    return null
  }
  return formatSegmentId({
    chapterIndex: item.chapterIndex,
    paraIndex: item.paraIndex,
    spanIndex: item.spanIndex,
  })
}

function onLocatePending(item: MappingPendingItem): void {
  const segmentId = pendingSegmentId(item)
  if (segmentId) {
    locateText.value = segmentId
  } else if (item.chapterIndex !== null && item.chapterIndex !== undefined) {
    // 进度类记录只有章坐标：定位到该章开头。
    locateText.value = `ch${item.chapterIndex}:p0:s-1`
  } else {
    ui.notify('warning', '该记录没有可定位的坐标')
    return
  }
  void locateSegment()
}

function onAssignPending(item: MappingPendingItem): void {
  const segmentId = pendingSegmentId(item)
  if (!segmentId) return
  assignSegment.value = segmentId
}

function refreshPending(): void {
  void bookStore.loadMappingPending(bookStore.view?.revisionId ?? null)
}

async function onAssignConfirm(payload: {
  mode: 'character' | 'new' | 'clear'
  characterId?: number
  name?: string
}) {
  const segmentId = assignSegment.value
  assignSegment.value = null
  if (!segmentId) return
  try {
    await bookStore.assignSegmentSpeaker(
      segmentId,
      payload.mode,
      payload.characterId,
      payload.name,
    )
    ui.notify('success', '已更新对白归属')
    refreshPending()
  } catch (error) {
    ui.reportError(error, '保存归属失败')
  }
}

/** 当前段的对白名称（对话框预选）；按 segment_id 精确查，不做文本搜索。 */
function currentSpeakerFor(): string | null {
  const segmentId = assignSegment.value
  const chapterView = view.value
  if (!segmentId || !chapterView) return null
  const locator = parseSegmentId(segmentId)
  if (!locator || locator.chapterIndex !== chapterView.chapterIndex) return null
  const paragraph = chapterView.paragraphs.find(
    (item) => item.paraIndex === locator.paraIndex,
  )
  if (!paragraph) return null
  let count = 0
  for (const segment of paragraph.segments) {
    if (segment.kind !== 'dialogue') continue
    if (count === locator.spanIndex) return segment.speaker
    count += 1
  }
  return null
}

watch(
  () => bookStore.view?.revisionId,
  (revisionId) => {
    void bookStore.loadMappingPending(revisionId ?? null)
  },
  { immediate: true },
)

onMounted(() => {
  if (!settings.loaded) {
    void settings.loadVoices().catch(() => undefined)
  }
})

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
        <div class="right-column">
          <CharacterPanel
            :characters="bookStore.characters"
            @rename="onRenameCharacter"
            @edit-voice="onEditCharacterVoice"
            @preview="onPreviewCharacter"
            @auto-assign="onAutoAssign"
          />
          <MappingPendingPanel
            :items="bookStore.mappingPending"
            :loading="bookStore.mappingLoading"
            :error="bookStore.mappingError"
            @locate="onLocatePending"
            @assign="onAssignPending"
            @refresh="refreshPending"
          />
        </div>
      </template>
    </Splitter>

    <SpeakerAssignDialog
      v-if="assignSegment"
      :characters="bookStore.characters"
      :current-speaker="currentSpeakerFor()"
      @confirm="onAssignConfirm"
      @cancel="assignSegment = null"
    />
    <CharacterEditDialog
      v-if="editingCharacter"
      :character="editingCharacter"
      :drivers="settings.drivers"
      :current-driver="settings.currentDriver"
      @save="onSaveCharacter"
      @cancel="editingCharacter = null"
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
.right-column {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.right-column :deep(.character-panel) {
  flex: 1 1 55%;
}
.right-column :deep(.mapping-panel) {
  flex: 1 1 45%;
}
</style>
