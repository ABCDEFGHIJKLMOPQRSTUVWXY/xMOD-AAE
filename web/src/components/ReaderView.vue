<script setup lang="ts">
// 阅读区：runs 渲染 + 播放高亮 + hover/右键（Qt ReaderView 语义）+ 点击定位。
//
// - 点击段落任一 run：定位所在 chunk → seek-chunk（Qt chunk_clicked）。
// - 右键：dialogue run 提供「角色：X / 指定角色…/重新分析此处」；narration
//   run 仅「重新分析此处」（Qt _speaker_at 语义：非对白无「指定角色」）。
// - 播放中当前段自动滚动（rAF + scrollIntoView nearest）。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ChapterView, Paragraph, ViewChunk } from '../api/types'
import { usePlayerStore } from '../stores/player'
import { buildRuns, dialogueSpanIndexOf } from '../reader/model'
import type { TextRun } from '../reader/model'
import { speakerTooltip } from '../reader/segment'
import type { ParagraphRange } from '../reader/segment'

const props = withDefaults(
  defineProps<{
    view: ChapterView
    /** 按片段 ID 定位到的高亮区间。 */
    located?: ParagraphRange | null
    /** 上次阅读/播放位置（chunk 区间）。 */
    resume?: ParagraphRange | null
  }>(),
  { located: null, resume: null },
)
const emit = defineEmits<{
  (e: 'seek-chunk', index: number): void
  (e: 'reanalyze', paraIndex: number): void
  (e: 'assign-segment', segmentId: string): void
}>()

const player = usePlayerStore()
const container = ref<HTMLElement | null>(null)
const menuElement = ref<HTMLElement | null>(null)

interface MenuItem {
  label?: string
  disabled?: boolean
  action?: () => void
  separator?: boolean
}
const menu = ref<{ x: number; y: number; items: MenuItem[] } | null>(null)

const activeRange = computed<{ paraIndex: number; start: number; end: number } | null>(
  () => {
    const snapshot = player.snapshot
    if (snapshot.bookId !== props.view.bookId || snapshot.chapterIndex !== props.view.chapterIndex) return null
    if (
      player.currentParaIndex === null ||
      player.currentStart === null ||
      player.currentEnd === null
    ) {
      return snapshot.playing
        ? props.view.chunks.find((chunk) => chunk.index === snapshot.chunkIndex) ?? null
        : null
    }
    return {
      paraIndex: player.currentParaIndex,
      start: player.currentStart,
      end: player.currentEnd,
    }
  },
)

const headingParagraph = computed(() => props.view.paragraphs.find(
  (paragraph) => paragraph.paraIndex === 0 && paragraph.text.trim() === props.view.title.trim(),
))

const chunksByParagraph = computed(() => {
  const groups = new Map<number, ViewChunk[]>()
  for (const chunk of props.view.chunks) {
    const group = groups.get(chunk.paraIndex)
    if (group) group.push(chunk)
    else groups.set(chunk.paraIndex, [chunk])
  }
  return groups
})

function overlaps(
  run: TextRun,
  range: ParagraphRange | null | undefined,
  paraIndex: number,
): boolean {
  if (!range || range.paraIndex !== paraIndex) return false
  return run.start < range.end && run.end > range.start
}

function tooltipOf(run: TextRun): string | undefined {
  return run.kind === 'dialogue' ? speakerTooltip(run.speaker, run.speakerSource) : undefined
}

function runsOf(para: Paragraph): TextRun[] {
  const active =
    activeRange.value && activeRange.value.paraIndex === para.paraIndex
      ? { start: activeRange.value.start, end: activeRange.value.end }
      : null
  const bounds = (chunksByParagraph.value.get(para.paraIndex) ?? []).flatMap((chunk) => [chunk.start, chunk.end])
  for (const range of [props.located, props.resume]) {
    if (range?.paraIndex === para.paraIndex) bounds.push(range.start, range.end)
  }
  return buildRuns(para, active, bounds)
}

function chunkIndexOf(paraIndex: number, offset: number): number | null {
  const chunk = chunksByParagraph.value.get(paraIndex)?.find((c) => c.start <= offset && offset < c.end)
  return chunk ? chunk.index : null
}

function segmentIdOf(para: Paragraph, offset: number): string | null {
  const span = dialogueSpanIndexOf(para, offset)
  if (span === null) return null
  return `ch${props.view.chapterIndex}:p${para.paraIndex}:s${span}`
}

// ── 点击定位播放（Qt chunk_clicked）────────────────────────────
function onRunClick(para: Paragraph, run: TextRun) {
  if (window.getSelection()?.toString()) return
  const offset = Math.floor((run.start + run.end) / 2)
  const index = chunkIndexOf(para.paraIndex, offset)
  if (index !== null) emit('seek-chunk', index)
}

// ── 右键菜单 ───────────────────────────────────────────────────
async function onRunContext(e: MouseEvent, para: Paragraph, run: TextRun) {
  e.preventDefault()
  const offset = Math.floor((run.start + run.end) / 2)
  const items: MenuItem[] = []
  if (run.kind === 'dialogue') {
    items.push({ label: tooltipOf(run) ?? '', disabled: true })
    const segmentId = segmentIdOf(para, offset)
    if (segmentId) {
      items.push({
        label: '指定角色…',
        action: () => emit('assign-segment', segmentId),
      })
    }
    items.push({ separator: true })
  }
  items.push({
    label: '重新分析此处',
    action: () => emit('reanalyze', para.paraIndex),
  })
  menu.value = { x: e.clientX, y: e.clientY, items }
  const opened = menu.value
  await nextTick()
  if (menu.value !== opened || !menuElement.value) return
  const { width, height } = menuElement.value.getBoundingClientRect()
  opened.x = Math.max(8, Math.min(opened.x, window.innerWidth - width - 8))
  opened.y = Math.max(8, Math.min(opened.y, window.innerHeight - height - 8))
}

function closeMenu() {
  menu.value = null
}

function onGlobalClick() {
  closeMenu()
}

// ── 自动滚动到播放段（rAF + scrollIntoView nearest）──────────────
let rafId = 0
// 长段落可能跨越多屏，滚动到实际片段。
watch(
  () => props.located,
  async (range) => {
    if (!range) return
    await nextTick()
    container.value
      ?.querySelector<HTMLElement>(`[data-para="${range.paraIndex}"] .located`)
      ?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  },
)

watch(
  [activeRange, () => player.playing],
  async () => {
    if (activeRange.value == null || !player.playing) return
    await nextTick()
    cancelAnimationFrame(rafId)
    rafId = requestAnimationFrame(() => {
      const el = container.value?.querySelector<HTMLElement>(
        `[data-para="${activeRange.value?.paraIndex}"] .active`,
      )
      el?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
    })
  },
)

onMounted(() => window.addEventListener('click', onGlobalClick, true))
onBeforeUnmount(() => {
  window.removeEventListener('click', onGlobalClick, true)
  cancelAnimationFrame(rafId)
})
</script>

<template>
  <div ref="container" class="reader">
    <article class="chapter-content">
      <h1 v-if="!headingParagraph" class="chapter-title">{{ view.title }}</h1>
      <component
        v-for="para in view.paragraphs"
        :is="para === headingParagraph ? 'h1' : 'p'"
        :key="para.paraIndex"
        :data-para="para.paraIndex"
        :class="para === headingParagraph ? 'chapter-title' : 'paragraph'"
      >
        <span
          v-for="(run, i) in runsOf(para)"
          :key="i"
          :class="{
            dialogue: run.kind === 'dialogue',
            narration: run.kind === 'narration',
            manual: run.kind === 'dialogue' && run.speakerSource === 'manual',
            unknown: run.kind === 'dialogue' && !run.speaker,
            active: run.active,
            located: overlaps(run, located, para.paraIndex),
            resume: overlaps(run, resume, para.paraIndex),
          }"
          :title="tooltipOf(run)"
          @click="onRunClick(para, run)"
          @contextmenu="onRunContext($event, para, run)"
        >{{ run.text }}</span>
      </component>
    </article>

    <div
      v-if="menu"
      ref="menuElement"
      class="ctx-menu"
      :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
      @click.stop
    >
      <template v-for="(item, i) in menu.items" :key="i">
        <div v-if="item.separator" class="ctx-sep" />
        <div
          v-else
          class="ctx-item"
          :class="{ disabled: item.disabled }"
          @click="
            () => {
              if (!item.disabled && item.action) item.action()
              closeMenu()
            }
          "
        >
          {{ item.label }}
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.reader {
  height: 100%;
  overflow-y: auto;
  background: var(--surface);
  color: var(--text);
  scrollbar-gutter: stable;
}
.chapter-content {
  max-width: 52rem;
  margin-inline: auto;
  padding: clamp(22px, 4vw, 56px) clamp(16px, 4vw, 44px) 48px;
  overflow-wrap: anywhere;
}
.chapter-title {
  font-weight: 700;
  font-size: clamp(21px, 3vw, 29px);
  line-height: 1.4;
  margin: 0 0 22px;
}
.paragraph {
  margin: 0 0 1em;
  font-size: clamp(17px, 1.7vw, 19px);
  line-height: 1.95;
}
.dialogue {
  color: #194583;
}
.manual {
  text-decoration: underline solid var(--success);
  text-underline-offset: 3px;
}
.unknown {
  text-decoration: underline dotted var(--danger);
  text-underline-offset: 3px;
}
.located {
  background: #dae9ff;
  outline: 1px solid #6f9ad7;
}
.active {
  background: #ffe595;
  color: #362704;
}
.resume {
  box-shadow: inset 0 -2px #b37319;
}
.ctx-menu {
  position: fixed;
  z-index: 999;
  min-width: 160px;
  background: var(--surface);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 4px;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.18);
  padding: 4px 0;
}
.ctx-item {
  padding: 6px 14px;
  font-size: 13px;
  cursor: pointer;
}
.ctx-item:hover:not(.disabled) {
  background: rgba(24, 160, 88, 0.12);
}
.ctx-item.disabled {
  color: var(--muted);
  cursor: default;
}
.ctx-sep {
  height: 1px;
  background: rgba(0, 0, 0, 0.1);
  margin: 4px 0;
}
</style>
