// 播放会话 store：镜像服务端 PlaybackSnapshot + SSE 事件对齐。
//
// 事件驱动唯一数据源：App 维护单一 SSE 连接，将 playback 事件分发到
// `applyEvent`；断线重连（onopen）后拉取 /playback/state 快照对齐。
// play/pause/... 动作一律 POST 到服务端、由回推事件更新本地态。
// HTMLAudio 播放引擎在 Phase 5 接入：届时消费 `play` 事件并回注 ack。
import { defineStore } from 'pinia'
import { apiGet, apiPost } from '../api/client'
import { fetchPlaybackSnapshot } from '../api/sse'
import type { EventName } from '../api/sse'
import type { PlaybackEvent, PlaybackSnapshot } from '../api/types'
import { AudioEngine } from '../audio/engine'

interface PlayerState {
  snapshot: PlaybackSnapshot
  connected: boolean
  currentParaIndex: number | null
  currentStart: number | null
  currentEnd: number | null
  lastPlayUrl: string | null
  lastRate: number
  bufferingIndex: number | null
  error: string | null
}

// HTMLAudio 引擎做成模块级非响应式单例，避免 Pinia unwrap 与 class 私有成员冲突。
let engineInstance: AudioEngine | null = null

const emptySnapshot = (): PlaybackSnapshot => ({
  loaded: false,
  bookId: null,
  chapterIndex: 0,
  chapterTitle: '',
  chunkIndex: 0,
  totalChunks: 0,
  playing: false,
  paused: false,
  waiting: null,
  speed: 1,
  volume: 0.8,
  error: null,
})

export const usePlayerStore = defineStore('player', {
  state: (): PlayerState => ({
    snapshot: emptySnapshot(),
    connected: false,
    currentParaIndex: null,
    currentStart: null,
    currentEnd: null,
    lastPlayUrl: null,
    lastRate: 1,
    bufferingIndex: null,
    error: null,
  }),

  getters: {
    playing: (s) => s.snapshot.playing,
    paused: (s) => s.snapshot.paused,
    loaded: (s) => s.snapshot.loaded,
    activeChunkIndex: (s) => s.snapshot.chunkIndex,
  },

  actions: {
    /** 应用服务端快照（断线重连/初次连接后对齐）。 */
    align(snapshot: PlaybackSnapshot): void {
      this.snapshot = snapshot
      this.error = snapshot.error
    },

    ensureEngine(): AudioEngine {
      if (!engineInstance) {
        const store = this
        engineInstance = new AudioEngine({
          onStarted: (index) => {
            void store.ackStarted(index).catch(() => undefined)
          },
          onEnded: (index) => {
            void store.ackEnded(index).catch(() => undefined)
          },
          onError: (index, message) => {
            store.error = message
            void store.ackAudioError(index, message).catch(() => undefined)
          },
        })
      }
      return engineInstance
    },

    async refreshState(): Promise<void> {
      this.align(await apiGet<PlaybackSnapshot>('/playback/state'))
    },

    /** 断线重连 onopen：快照对齐。 */
    onReconnected(): void {
      this.connected = true
      void fetchPlaybackSnapshot().then((s) => this.align(s)).catch(() => undefined)
    },

    /** 统一 playback 事件入口（App 的 SSE 路由调用）。 */
    applyEvent(event: string, data: PlaybackEvent | null): void {
      if (!data) return
      switch (event as EventName) {
        case 'state_changed':
          this.snapshot.playing = Boolean(data.playing)
          this.snapshot.paused = Boolean(data.paused)
          if (!data.playing) {
            this.bufferingIndex = null
            this.currentParaIndex = null
            this.currentStart = null
            this.currentEnd = null
            this.ensureEngine().stop()
          }
          break
        case 'chunk_changed':
          this.snapshot.chunkIndex = Number(data.index ?? 0)
          this.currentParaIndex = data.paraIndex ?? null
          this.currentStart = data.start ?? null
          this.currentEnd = data.end ?? null
          this.bufferingIndex = null
          break
        case 'progress_updated':
          this.snapshot.chunkIndex = Number(data.index ?? 0)
          this.snapshot.totalChunks = Number(data.total ?? 0)
          break
        case 'play':
          this.lastPlayUrl = data.url ?? null
          this.lastRate = Number(data.rate ?? 1)
          this.snapshot.playing = true
          this.snapshot.paused = false
          if (data.index !== undefined && data.url) {
            this.ensureEngine().play(
              Number(data.index),
              String(data.url),
              Number(data.rate ?? 1),
              this.snapshot.volume,
            )
          }
          break
        case 'buffering':
          this.bufferingIndex = data.index ?? null
          break
        case 'pause':
          this.snapshot.playing = true
          this.snapshot.paused = true
          this.ensureEngine().pause()
          break
        case 'resume':
          this.snapshot.playing = true
          this.snapshot.paused = false
          this.ensureEngine().setRate(Number(this.snapshot.speed))
          this.ensureEngine().resume()
          break
        case 'stop':
        case 'playback_finished':
          this.snapshot.playing = false
          this.snapshot.paused = false
          this.bufferingIndex = null
          this.ensureEngine().stop()
          break
        case 'playback_error':
          this.snapshot.playing = false
          this.error = data.message ? String(data.message) : '播放出错'
          break
        default:
          break
      }
    },

    async load(bookId: string, chapterIndex: number): Promise<void> {
      await apiPost('/playback/load', { bookId, chapterIndex })
      await this.refreshState()
    },

    async play(bookId?: string, chapterIndex?: number): Promise<void> {
      const body: Record<string, unknown> = {}
      if (bookId) body.bookId = bookId
      if (chapterIndex !== undefined) body.chapterIndex = chapterIndex
      await apiPost('/playback/play', body)
      await this.refreshState()
    },

    async pause(): Promise<void> {
      await apiPost('/playback/pause')
    },

    async stop(): Promise<void> {
      await apiPost('/playback/stop')
      await this.refreshState()
    },

    async next(): Promise<void> {
      await apiPost('/playback/next')
    },

    async prev(): Promise<void> {
      await apiPost('/playback/prev')
    },

    async seek(index: number): Promise<void> {
      await apiPost('/playback/seek', { index })
    },

    async setSpeed(speed: number): Promise<void> {
      this.snapshot.speed = speed
      await apiPost('/playback/speed', { speed })
    },

    async setVolume(volume: number): Promise<void> {
      this.snapshot.volume = volume
      this.ensureEngine().setVolume(volume)
      await apiPost('/playback/volume', { volume })
    },

    // ── 客户端 ack（Phase 5 HTMLAudio 引擎回注）────────────────
    async ackStarted(index: number): Promise<void> {
      await apiPost('/playback/ack/chunk-started', { index })
    },

    async ackEnded(index: number): Promise<void> {
      await apiPost('/playback/ack/chunk-ended', { index })
    },

    async ackAudioError(index: number, message = ''): Promise<void> {
      await apiPost('/playback/ack/audio-error', { index, message })
    },
  },
})
