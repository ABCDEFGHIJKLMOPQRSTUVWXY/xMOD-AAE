<script setup lang="ts">
// 三栏可拖拽分栏（左/中/右），宽度记忆放 localStorage —— 复刻 QSplitter 体验。
import { onBeforeUnmount, ref } from 'vue'

const props = defineProps<{
  storageKey: string
  leftWidth?: number
  rightWidth?: number
  minLeft?: number
  minRight?: number
  narrowPane?: 'left' | 'center' | 'right'
}>()

const KEY_LEFT = `xmod.split.${props.storageKey}.left`
const KEY_RIGHT = `xmod.split.${props.storageKey}.right`

function stored(key: string, fallback: number): number {
  const raw = localStorage.getItem(key)
  if (!raw) return fallback
  const n = Number(raw)
  return Number.isFinite(n) && n > 0 ? n : fallback
}

const leftWidth = ref(stored(KEY_LEFT, props.leftWidth ?? 180))
const rightWidth = ref(stored(KEY_RIGHT, props.rightWidth ?? 280))

const minLeft = props.minLeft ?? 120
const minRight = props.minRight ?? 160

interface DragState {
  divider: 'left' | 'right'
  startX: number
  startLeft: number
  startRight: number
  containerWidth: number
}

let drag: DragState | null = null

function onPointerDown(divider: 'left' | 'right', e: PointerEvent) {
  const container = (e.currentTarget as HTMLElement).parentElement as HTMLElement
  drag = {
    divider,
    startX: e.clientX,
    startLeft: leftWidth.value,
    startRight: rightWidth.value,
    containerWidth: container.getBoundingClientRect().width,
  }
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', onPointerUp)
  document.body.style.cursor = 'col-resize'
  e.preventDefault()
}

function onPointerMove(e: PointerEvent) {
  if (!drag) return
  const dx = e.clientX - drag.startX
  if (drag.divider === 'left') {
    leftWidth.value = Math.max(minLeft, Math.min(drag.containerWidth * 0.24, drag.startLeft + dx))
  } else {
    rightWidth.value = Math.max(minRight, Math.min(drag.containerWidth * 0.32, drag.startRight - dx))
  }
}

function onPointerUp() {
  if (!drag) return
  localStorage.setItem(KEY_LEFT, String(Math.round(leftWidth.value)))
  localStorage.setItem(KEY_RIGHT, String(Math.round(rightWidth.value)))
  drag = null
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerUp)
  document.body.style.cursor = ''
}

onBeforeUnmount(() => {
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerUp)
  document.body.style.cursor = ''
})
</script>

<template>
  <div class="splitter" :data-narrow-pane="narrowPane ?? 'center'">
    <section class="pane left" :style="{ width: `${leftWidth}px` }">
      <slot name="left" />
    </section>
    <div class="divider" @pointerdown="onPointerDown('left', $event)" />
    <section class="pane center">
      <slot name="center" />
    </section>
    <div class="divider" @pointerdown="onPointerDown('right', $event)" />
    <section class="pane right" :style="{ width: `${rightWidth}px` }">
      <slot name="right" />
    </section>
  </div>
</template>

<style scoped>
.splitter {
  display: flex;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}
.pane {
  overflow: hidden;
}
.pane.left {
  flex: 0 0 auto;
  max-width: 24%;
}
.pane.right {
  flex: 0 0 auto;
  max-width: 32%;
}
.pane.center {
  flex: 1 1 auto;
  min-width: 0;
}
.divider {
  flex: 0 0 5px;
  cursor: col-resize;
  border-inline: 1px solid var(--border);
  touch-action: none;
}
.divider:hover {
  background: var(--accent-soft);
}
@media (max-width: 820px) {
  .divider, .pane { display: none; }
  .splitter[data-narrow-pane='left'] .left,
  .splitter[data-narrow-pane='center'] .center,
  .splitter[data-narrow-pane='right'] .right {
    display: block;
    width: 100% !important;
    max-width: none;
  }
}
</style>
