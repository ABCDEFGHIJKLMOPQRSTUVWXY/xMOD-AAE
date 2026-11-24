<script setup lang="ts">
// 阅读区：runs 渲染 + 播放高亮 + hover/右键（Qt ReaderView 语义）+ 点击定位。
//
// - 点击段落任一 run：定位所在 chunk → seek-chunk（Qt chunk_clicked）。
// - 右键：dialogue run 提供「角色：X / 指定角色…/重新分析此处」；narration
//   run 仅「重新分析此处」（Qt _speaker_at 语义：非对白无「指定角色」）。
// - 播放中当前段自动滚动（rAF + scrollIntoView nearest）。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ChapterView, Paragraph } from '../api/types'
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

interface MenuItem {
  label?: string
  disabled?: boolean
  action?: () => void
  separator?: boolean
}
const menu = ref<{ x: number; y: number; items: MenuItem[] } | null>(null)

const activeRange = computed<{ paraIndex: number; start: number; end: number } | null>(
  () => {
    if (
      player.currentParaIndex === null ||
      player.currentStart === null ||
      player.currentEnd === null
    ) {
      return null
    }
    if (player.snapshot.chapterIndex !== props.view.chapterIndex) return null
    return {
      paraIndex: player.currentParaIndex,
      start: player.currentStart,
      end: player.currentEnd,
    }
  },
)

const bodyParagraphs = computed(() =>
  props.view.paragraphs.filter((p) => {
    if (p.paraIndex !== 0) return true
    // 旧修订把章节标题放在第 0 段（golden 口径），跳过它避免标题重复；
    // 规范修订/序言的第 0 段可能是真实正文（短段/序言），不能按序号丢内容。
    return !(props.view.revisionKind === 'legacy' && p.text.trim() === props.view.title.trim())
  }),
)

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
  return buildRuns(para, active)
}

function chunkIndexOf(paraIndex: number, offset: number): number | null {
  const chunk = props.view.chunks.find(
    (c) => c.paraIndex === paraIndex && c.start <= offset && offset < c.end,
  )
  return chunk ? chunk.index : null
}

function segmentIdOf(para: Paragraph, offset: number): string | null {
  const span = dialogueSpanIndexOf(para, offset)
  if (span === null) return null
  return `ch${props.view.chapterIndex}:p${para.paraIndex}:s${span}`
}

// ── 点击定位播放（Qt chunk_clicked）────────────────────────────
function onRunClick(para: Paragraph, run: TextRun) {
  const offset = Math.floor((run.start + run.end) / 2)
  const index = chunkIndexOf(para.paraIndex, offset)
  if (index !== null) emit('seek-chunk', index)
}

// ── 右键菜单 ───────────────────────────────────────────────────
function onRunContext(e: MouseEvent, para: Paragraph, run: TextRun) {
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
}

function closeMenu() {
  menu.value = null
}

function onGlobalClick() {
  closeMenu()
}

// ── 自动滚动到播放段（rAF + scrollIntoView nearest）──────────────
let rafId = 0
// 按片段 ID 定位后滚动到目标段落（不改播放状态）。
watch(
  () => props.located?.paraIndex,
  async (paraIndex) => {
    if (paraIndex === undefined || paraIndex === null) return
    await nextTick()
    // jsdom 没有 scrollIntoView；浏览器里才有。
    container.value
      ?.querySelector<HTMLElement>(`[data-para="${paraIndex}"]`)
      ?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  },
)

watch(
  () => activeRange.value?.paraIndex,
  async () => {
    if (activeRange.value == null || !player.playing) return
    await nextTick()
    cancelAnimationFrame(rafId)
    rafId = requestAnimationFrame(() => {
      const el = container.value?.querySelector<HTMLElement>(
        `[data-para="${activeRange.value?.paraIndex}"]`,
      )
      el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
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
    <div class="chapter-title">{{ view.title }}</div>
    <p
      v-for="para in bodyParagraphs"
      :key="para.paraIndex"
      :data-para="para.paraIndex"
      class="paragraph"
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
      >{{ run.text }}</span
      >
    </p>

    <div
      v-if="menu"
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
  padding: 12px 20px 40px;
  height: 100%;
  overflow-y: auto;
  line-height: 1.9;
}
.chapter-title {
  font-weight: 700;
  font-size: 18px;
  margin: 8px 0 14px;
}
.paragraph {
  margin: 0 0 14px;
  font-size: 15px;
}
.dialogue {
  background: rgba(173, 216, 230, 0.38);
}
.narration {
  background: rgba(245, 245, 245, 0.3);
}
.manual {
  border-bottom: 2px solid rgba(24, 160, 88, 0.75);
}
.unknown {
  border-bottom: 1px dotted rgba(208, 48, 80, 0.7);
}
.active {
  background: rgba(255, 255, 0, 0.45);
  font-weight: 700;
}
.located {
  background: rgba(32, 128, 240, 0.3);
  outline: 1px solid rgba(32, 128, 240, 0.55);
}
.resume {
  border-bottom: 2px dotted rgba(208, 140, 48, 0.85);
}
.ctx-menu {
  position: fixed;
  z-index: 999;
  min-width: 160px;
  background: #fff;
  color: #222;
  border: 1px solid rgba(0, 0, 0, 0.15);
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
  color: #999;
  cursor: default;
}
.ctx-sep {
  height: 1px;
  background: rgba(0, 0, 0, 0.1);
  margin: 4px 0;
}
</style>
