<script setup lang="ts">
// 控制条：unicode 字形与 Qt ControlBar 一致；速度仅停止时可调。
import { computed } from 'vue'
import { usePlayerStore } from '../stores/player'

const player = usePlayerStore()

const playing = computed(() => player.playing && !player.paused)
const canPlay = computed(
  () => player.loaded && (player.snapshot.totalChunks > 0 || !playing.value),
)
const speedLabel = computed(() => `${player.snapshot.speed.toFixed(1)}x`)

function onPlayPause() {
  if (player.playing && !player.paused) void player.pause()
  else void player.play()
}
</script>

<template>
  <div class="control-bar">
    <button title="上一句" :disabled="!player.loaded" @click="player.prev()">⏮</button>
    <button
      class="main"
      :title="playing ? '暂停' : player.paused ? '继续' : '播放'"
      :disabled="!canPlay"
      @click="onPlayPause"
    >
      {{ playing || player.paused ? '⏸' : '▶' }}
    </button>
    <button title="停止" :disabled="!player.loaded" @click="player.stop()">⏹</button>
    <button title="下一句" :disabled="!player.loaded" @click="player.next()">⏭</button>

    <span class="label">速度:</span>
    <input
      v-model.number="player.snapshot.speed"
      class="slider"
      type="range"
      min="0.5"
      max="2"
      step="0.1"
      :disabled="player.playing"
      title="播放速度 (0.5x - 2.0x) — 仅停止时可调整"
      @change="player.setSpeed(Number(($event.target as HTMLInputElement).value))"
    />
    <span class="speed-label">{{ speedLabel }}</span>

    <span class="label">音量:</span>
    <input
      v-model.number="player.snapshot.volume"
      class="slider"
      type="range"
      min="0"
      max="1"
      step="0.05"
      title="音量"
      @change="player.setVolume(Number(($event.target as HTMLInputElement).value))"
    />

    <span v-if="player.bufferingIndex !== null" class="status buffering">
      合成中…
    </span>
    <span v-else-if="player.error" class="status error">{{ player.error }}</span>
    <span v-else class="status">
      {{
        player.snapshot.loaded
          ? `第 ${player.snapshot.chunkIndex + 1} 句 / ${player.snapshot.totalChunks} 句`
          : '就绪'
      }}
    </span>
  </div>
</template>

<style scoped>
.control-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px 12px;
  border-top: 1px solid rgba(128, 128, 128, 0.3);
  user-select: none;
}
button {
  width: 36px;
  height: 30px;
  font-size: 14px;
  cursor: pointer;
}
button.main {
  font-size: 16px;
}
.label {
  margin-left: 16px;
  font-size: 13px;
  color: rgba(0, 0, 0, 0.75);
}
.slider {
  width: 110px;
}
.speed-label {
  width: 40px;
  font-size: 13px;
}
.status {
  margin-left: 24px;
  font-size: 13px;
  color: #888;
}
.status.error {
  color: #d03050;
}
.status.buffering {
  color: #d08c30;
}
</style>
