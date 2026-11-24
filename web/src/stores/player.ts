// 播放会话 store：服务端 PlaybackSnapshot + 类型化 SSE 事件对齐。
//
// 事件驱动唯一数据源：App 维护单一 SSE 连接，把 playback 事件按事件名分发到
// applyEvent；断线重连（onopen）后拉取 /playback/state 快照对齐。
// 每个事件的 data 类型来自契约产物 EventPayloadMap（后端 events.py 定义），
// 因此这里不再有 PlaybackEvent 这种「任意字段袋子」，也不需要把事件载荷断言掉类型。
import { defineStore } from 'pinia'
import { describeError } from '../app/errors'
import { asVersioned } from '../app/events'
import { apiGet, apiPost, getClientId } from '../api/client'
import { fetchPlaybackSnapshot } from '../api/sse'
import type { AckResult, EventPayloadMap, PlaybackSnapshot } from '../api/types'
import { AudioEngine } from '../audio/engine'
import { useUiStore } from './ui'

/** 本 store 消费的播放事件子集（其余事件由其他 store/组件处理）。 */
export type PlaybackEventName =
  | 'state_changed'
  | 'chunk_changed'
  | 'progress_updated'
  | 'play'
  | 'buffering'
  | 'ready'
  | 'pause'
  | 'resume'
  | 'stop'
  | 'playback_finished'
  | 'chapter_finished'
  | 'playback_error'

/** 一次起播的待确认指令（P3-06）：ACK 带回去，服务端按票据校验。 */
export interface PlaybackTicket {
  sessionId: string
  generation: number
  playRequestId: string
  audioChunkId: string
}

interface PlayerState {
  snapshot: PlaybackSnapshot
  pending: PlaybackTicket | null
  connected: boolean
  currentParaIndex: number | null
  currentStart: number | null
  currentEnd: number | null
  lastPlayUrl: string | null
  lastRate: number
  bufferingIndex: number | null
  error: string | null
}

/** applyEvent 的接收者：只要求事件真正用到的字段，避免与 Pinia 实例类型互相引用。 */
interface PlayerTarget {
  snapshot: PlaybackSnapshot
  pending: PlaybackTicket | null
  currentParaIndex: number | null
  currentStart: number | null
  currentEnd: number | null
  lastPlayUrl: string | null
  lastRate: number
  bufferingIndex: number | null
  error: string | null
  ensureEngine(): AudioEngine
}

// HTMLAudio 引擎做成模块级非响应式单例，避免 Pinia unwrap 与 class 私有成员冲突。
let engineInstance: AudioEngine | null = null

const emptySnapshot = (): PlaybackSnapshot => ({
  loaded: false,
  sessionId: '',
  generation: 0,
  version: 0,
  activeClientId: '',
  pendingPlayRequestId: null,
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

// 事件 → 状态变更：键与载荷类型一一绑定，新增字段在这里就能被类型检查抓到。
const PLAYBACK_APPLIERS: {
  [K in PlaybackEventName]: (target: PlayerTarget, data: EventPayloadMap[K]) => void
} = {
  state_changed: (t, d) => {
    t.snapshot.playing = d.playing
    t.snapshot.paused = d.paused
    if (!d.playing) {
      t.bufferingIndex = null
      t.currentParaIndex = null
      t.currentStart = null
      t.currentEnd = null
      t.ensureEngine().stop()
    }
  },
  chunk_changed: (t, d) => {
    t.snapshot.chunkIndex = d.index
    t.currentParaIndex = d.paraIndex
    t.currentStart = d.start
    t.currentEnd = d.end
    t.bufferingIndex = null
  },
  progress_updated: (t, d) => {
    t.snapshot.chunkIndex = d.index
    t.snapshot.totalChunks = d.total
  },
  play: (t, d) => {
    t.pending = {
      sessionId: d.sessionId,
      generation: d.generation,
      playRequestId: d.playRequestId,
      audioChunkId: d.audioChunkId,
    }
    t.lastPlayUrl = d.url
    t.lastRate = d.rate
    t.snapshot.playing = true
    t.snapshot.paused = false
    t.ensureEngine().play(d.index, d.url, d.rate, t.snapshot.volume)
  },
  buffering: (t, d) => {
    t.bufferingIndex = d.index
  },
  ready: (t) => {
    t.bufferingIndex = null
  },
  pause: (t) => {
    t.snapshot.playing = true
    t.snapshot.paused = true
    t.ensureEngine().pause()
  },
  resume: (t) => {
    t.snapshot.playing = true
    t.snapshot.paused = false
    t.ensureEngine().setRate(t.snapshot.speed)
    t.ensureEngine().resume()
  },
  stop: (t) => {
    t.snapshot.playing = false
    t.snapshot.paused = false
    t.bufferingIndex = null
    t.pending = null
    t.ensureEngine().stop()
  },
  playback_finished: (t) => {
    t.snapshot.playing = false
    t.snapshot.paused = false
    t.bufferingIndex = null
    t.pending = null
    t.ensureEngine().stop()
  },
  chapter_finished: () => {
    // 服务端已自动装载下一章；客户端跟随刷新由 book store 处理。
  },
  playback_error: (t, d) => {
    t.snapshot.playing = false
    t.error = d.message || '播放出错'
  },
}

export const usePlayerStore = defineStore('player', {
  state: (): PlayerState => ({
    snapshot: emptySnapshot(),
    pending: null,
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
    /** 本标签页是否持有播放控制权（空 activeClientId = 过渡期旧客户端）。 */
    isActiveClient: (s) =>
      !s.snapshot.activeClientId ||
      s.snapshot.activeClientId === getClientId(),
    /** 另一标签页在控制播放：本页只观察，控制按钮需先接管。 */
    observing: (s) =>
      s.snapshot.loaded &&
      !!s.snapshot.activeClientId &&
      s.snapshot.activeClientId !== getClientId(),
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
      void fetchPlaybackSnapshot()
        .then((s) => this.align(s))
        .catch(() => undefined)
    },

    /** 统一 playback 事件入口（App 的 SSE 路由调用）。 */
    applyEvent<K extends PlaybackEventName>(
      event: K,
      data: EventPayloadMap[K],
    ): void {
      // 带信封的事件推进本地版本水位：后续同/低版本事件会被路由层丢弃。
      const envelope = asVersioned(data)
      if (envelope) {
        this.snapshot.generation = Math.max(
          this.snapshot.generation,
          envelope.generation,
        )
        this.snapshot.version = Math.max(this.snapshot.version, envelope.version)
        if (!this.snapshot.sessionId) this.snapshot.sessionId = envelope.sessionId
      }
      const applier = PLAYBACK_APPLIERS[event] as (
        target: PlayerTarget,
        payload: EventPayloadMap[K],
      ) => void
      applier(this, data)
    },

    /** 命令失败统一反馈：冲突提示接管，其余弹通知；不吞掉服务端 message。 */
    reportCommandError(error: unknown): void {
      const ui = useUiStore()
      const info = describeError(error)
      if (info.code === 'conflict') {
        ui.notify('warning', '另一标签页正在控制播放；如需继续，请点击「接管播放」。')
        return
      }
      ui.reportError(error, '播放控制失败')
    },

    /** 显式接管播放控制权（P3-06 takeover）：旧标签页代次立即失效。 */
    async takeover(): Promise<void> {
      try {
        await apiPost('/playback/takeover', { clientId: getClientId() })
        await this.refreshState()
        useUiStore().notify('success', '已接管播放控制权')
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async load(bookId: string, chapterIndex: number): Promise<void> {
      try {
        await apiPost('/playback/load', { bookId, chapterIndex })
        await this.refreshState()
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async play(bookId?: string, chapterIndex?: number): Promise<void> {
      const body: { bookId?: string; chapterIndex?: number } = {}
      if (bookId) body.bookId = bookId
      if (chapterIndex !== undefined) body.chapterIndex = chapterIndex
      try {
        await apiPost('/playback/play', body)
        await this.refreshState()
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async pause(): Promise<void> {
      try {
        await apiPost('/playback/pause')
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async stop(): Promise<void> {
      try {
        await apiPost('/playback/stop')
        await this.refreshState()
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async next(): Promise<void> {
      try {
        await apiPost('/playback/next')
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async prev(): Promise<void> {
      try {
        await apiPost('/playback/prev')
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async seek(index: number): Promise<void> {
      try {
        await apiPost('/playback/seek', { index })
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async setSpeed(speed: number): Promise<void> {
      this.snapshot.speed = speed
      try {
        await apiPost('/playback/speed', { speed })
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    async setVolume(volume: number): Promise<void> {
      this.snapshot.volume = volume
      this.ensureEngine().setVolume(volume)
      try {
        await apiPost('/playback/volume', { volume })
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    // ── 客户端 ack（HTMLAudio 引擎回注；带票据即严格校验）────────
    ticketBody(): Record<string, unknown> {
      const ticket = this.pending
      return ticket
        ? {
            sessionId: ticket.sessionId,
            generation: ticket.generation,
            playRequestId: ticket.playRequestId,
            audioChunkId: ticket.audioChunkId,
          }
        : {}
    },

    async ackStarted(index: number): Promise<void> {
      await apiPost<AckResult>('/playback/ack/chunk-started', {
        index,
        ...this.ticketBody(),
      })
    },

    async ackEnded(index: number): Promise<void> {
      await apiPost<AckResult>('/playback/ack/chunk-ended', {
        index,
        ...this.ticketBody(),
      })
    },

    async ackAudioError(index: number, message = ''): Promise<void> {
      await apiPost<AckResult>('/playback/ack/audio-error', {
        index,
        message,
        ...this.ticketBody(),
      })
    },
  },
})