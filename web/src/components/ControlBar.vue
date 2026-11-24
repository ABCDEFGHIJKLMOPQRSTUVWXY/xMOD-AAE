<script setup lang="ts">
// 控制条（P4-07）：播放/暂停/停止/上一句/下一句 + 速度/音量；
// 非活动标签页显示「观察 + 接管」，自动播放被拦截时给手势恢复入口。
import { computed } from 'vue'
import { usePlayerStore } from '../stores/player'

const player = usePlayerStore()

const playing = computed(() => player.playing && !player.paused)
const observing = computed(() => player.observing)
const blocked = computed(() => player.blocked)
const canPlay = computed(
  () => player.loaded && (player.snapshot.totalChunks > 0 || !playing.value),
)
const speedLabel = computed(() => `${player.snapshot.speed.toFixed(1)}x`)
const transportDisabled = computed(() => !player.loaded || observing.value)

function onPlayPause(): void {
  if (observing.value) return
  if (player.playing && !player.paused) void player.pause()
  else void player.play()
}
</script>

<template>
  <div class="control-bar">
    <button title="上一句" :disabled="transportDisabled" @click="player.prev()">⏮</button>
    <button
      class="main"
      :title="playing ? '暂停' : player.paused ? '继续' : '播放'"
      :disabled="!canPlay || observing"
      @click="onPlayPause"
    >
      {{ playing || player.paused ? '⏸' : '▶' }}
    </button>
    <button title="停止" :disabled="transportDisabled" @click="player.stop()">⏹</button>
    <button title="下一句" :disabled="transportDisabled" @click="player.next()">⏭</button>

    <span class="label">速度:</span>
    <input
      v-model.number="player.snapshot.speed"
      class="slider"
      type="range"
      min="0.5"
      max="2"
      step="0.1"
      :disabled="player.playing || observing"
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

    <span v-if="observing" class="status observe">另一标签页正在控制播放</span>
    <button v-if="observing" class="action takeover" type="button" @click="player.takeover()">
      接管播放
    </button>

    <template v-else-if="blocked">
      <span class="status blocked">浏览器拦截了自动播放</span>
      <button class="action" type="button" @click="player.resumeBlocked()">继续播放</button>
    </template>

    <template v-else-if="player.error">
      <span class="status error">{{ player.error }}</span>
      <button
        class="action"
        type="button"
        :disabled="!player.loaded"
        title="从当前句重试"
        @click="player.play()"
      >
        重试
      </button>
    </template>

    <span v-else-if="player.bufferingIndex !== null" class="status buffering">
      合成中…
    </span>
    <span v-else class="status">
      {{
        player.loaded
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
button.action {
  width: auto;
  font-size: 12px;
  padding: 3px 10px;
}
button.takeover {
  font-weight: 600;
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
.status.observe {
  color: #2080f0;
}
.status.blocked {
  color: #d08c30;
}
</style>
