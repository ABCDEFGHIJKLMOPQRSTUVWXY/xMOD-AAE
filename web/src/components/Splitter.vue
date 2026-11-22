<script setup lang="ts">
// 三栏可拖拽分栏（左/中/右），宽度记忆放 localStorage —— 复刻 QSplitter 体验。
import { onBeforeUnmount, ref } from 'vue'

const props = defineProps<{
  storageKey: string
  leftWidth?: number
  rightWidth?: number
  minLeft?: number
  minRight?: number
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
  document.body.style.cursor = 'col-resize'
  e.preventDefault()
}

function onPointerMove(e: PointerEvent) {
  if (!drag) return
  const dx = e.clientX - drag.startX
  if (drag.divider === 'left') {
    leftWidth.value = Math.max(minLeft, Math.min(drag.containerWidth - 300, drag.startLeft + dx))
  } else {
    rightWidth.value = Math.max(minRight, Math.min(drag.containerWidth - 200, drag.startRight - dx))
  }
}

function onPointerUp() {
  if (!drag) return
  localStorage.setItem(KEY_LEFT, String(Math.round(leftWidth.value)))
  localStorage.setItem(KEY_RIGHT, String(Math.round(rightWidth.value)))
  drag = null
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  document.body.style.cursor = ''
}

onBeforeUnmount(() => {
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  document.body.style.cursor = ''
})
</script>

<template>
  <div class="splitter">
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
  height: 100%;
  overflow: hidden;
}
.pane {
  overflow: hidden;
}
.pane.left {
  flex: 0 0 auto;
  border-right: 1px solid rgba(128, 128, 128, 0.25);
}
.pane.right {
  flex: 0 0 auto;
  border-left: 1px solid rgba(128, 128, 128, 0.25);
}
.pane.center {
  flex: 1 1 auto;
  min-width: 0;
}
.divider {
  flex: 0 0 5px;
  cursor: col-resize;
  background: transparent;
}
.divider:hover {
  background: rgba(24, 160, 88, 0.35);
}
</style>
