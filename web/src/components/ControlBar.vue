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
  <div class="control-bar" aria-label="播放控制">
    <div class="transport">
    <button title="上一句" :disabled="transportDisabled" @click="player.prev()">⏮</button>
    <button
      class="main"
      :title="playing ? '暂停' : player.paused ? '继续' : '播放'"
      :disabled="!canPlay || observing"
      @click="onPlayPause"
    >
      {{ playing ? '⏸' : '▶' }}
    </button>
    <button title="停止" :disabled="transportDisabled" @click="player.stop()">⏹</button>
    <button title="下一句" :disabled="transportDisabled" @click="player.next()">⏭</button>
    </div>

    <div class="audio-options">
    <label class="label" for="playback-speed">速度</label>
    <input
      id="playback-speed"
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

    <label class="label" for="playback-volume">音量</label>
    <input
      id="playback-volume"
      v-model.number="player.snapshot.volume"
      class="slider"
      type="range"
      min="0"
      max="1"
      step="0.05"
      title="音量"
      @change="player.setVolume(Number(($event.target as HTMLInputElement).value))"
    />
    </div>

    <div class="playback-status">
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
  </div>
</template>

<style scoped>
.control-bar {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 18px;
  padding: 8px clamp(10px, 2.5vw, 28px);
  border-top: 1px solid var(--border);
  background: var(--surface);
  user-select: none;
}
.transport, .audio-options, .playback-status {
  display: flex;
  align-items: center;
  gap: 6px;
}
.audio-options, .playback-status { flex-wrap: wrap; }
button {
  min-width: 34px;
  min-height: 32px;
  font-size: 14px;
  cursor: pointer;
}
button.main {
  font-size: 16px;
  color: white;
  background: var(--accent);
  border-color: var(--accent);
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
  font-size: 13px;
  color: var(--muted);
}
.slider {
  width: clamp(54px, 10vw, 110px);
  margin: 0;
  accent-color: var(--accent);
}
.speed-label {
  width: 40px;
  font-size: 13px;
}
.status {
  font-size: 13px;
  color: var(--muted);
  overflow-wrap: anywhere;
}
.status.error {
  color: var(--danger);
}
.status.buffering, .status.blocked { color: var(--warning); }
.status.observe {
  color: var(--accent);
}
</style>
