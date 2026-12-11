// 播放会话 store：服务端 PlaybackSnapshot + 类型化 SSE 事件对齐（P4-07）。
//
// 每个播放动作都带四标识（session/generation/playRequestId/audioChunkId）：
// - 引擎回调只回传产生它的那次起播标识；只有与当前待确认指令一致才 ACK；
// - 快照恢复（刷新/重连）会按快照重建 URL 与票据，把实际 Audio 校正到服务端状态；
// - 单活动标签页：非活动标签页只观察，显式接管后才允许推进正文。
import { defineStore } from 'pinia'
import { describeError } from '../app/errors'
import { asVersioned } from '../app/events'
import { apiGet, apiPost, getClientId } from '../api/client'
import { fetchPlaybackSnapshot } from '../api/sse'
import type { AckResult, EventPayloadMap, PlaybackSnapshot } from '../api/types'
import { AudioEngine } from '../audio/engine'
import type { PlayIdentity, PlayOutcome } from '../audio/engine'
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

export interface LastPlay {
  identity: PlayIdentity
  url: string
  rate: number
}

interface PlayerState {
  snapshot: PlaybackSnapshot
  pending: PlayIdentity | null
  connected: boolean
  currentParaIndex: number | null
  currentStart: number | null
  currentEnd: number | null
  lastPlay: LastPlay | null
  bufferingIndex: number | null
  blocked: boolean
  error: string | null
}

/** applyEvent 的接收者：只要求事件真正用到的字段，避免与 Pinia 实例类型互相引用。 */
interface PlayerTarget {
  snapshot: PlaybackSnapshot
  pending: PlayIdentity | null
  currentParaIndex: number | null
  currentStart: number | null
  currentEnd: number | null
  bufferingIndex: number | null
  blocked: boolean
  error: string | null
  lastPlay: LastPlay | null
  ensureEngine(): AudioEngine
  syncEngine(): void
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

/** 本标签页只是观察者：另一标签页持有播放控制权（空 activeClientId = 过渡期旧客户端）。 */
function isObserver(snapshot: PlaybackSnapshot): boolean {
  return !!snapshot.activeClientId && snapshot.activeClientId !== getClientId()
}

function identityOf(event: EventPayloadMap['play']): PlayIdentity {
  return {
    sessionId: event.sessionId,
    generation: event.generation,
    playRequestId: event.playRequestId,
    audioChunkId: event.audioChunkId,
    index: event.index,
  }
}

// 事件 → 状态变更：键与载荷类型一一绑定，新增字段在这里就能被类型检查抓到。
const PLAYBACK_APPLIERS: {
  [K in PlaybackEventName]: (target: PlayerTarget, data: EventPayloadMap[K]) => void
} = {
  state_changed: (t, d) => {
    t.snapshot.playing = d.playing
    t.snapshot.paused = d.paused
    if (d.bookId !== undefined) {
      t.snapshot.bookId = d.bookId
      t.snapshot.loaded = !!d.bookId
    }
    if (d.chapterIndex != null) t.snapshot.chapterIndex = d.chapterIndex
    if (d.chapterTitle != null) t.snapshot.chapterTitle = d.chapterTitle
    if (d.chunkIndex != null) t.snapshot.chunkIndex = d.chunkIndex
    if (d.totalChunks != null) t.snapshot.totalChunks = d.totalChunks
    if (!d.playing) t.snapshot.pendingPlayRequestId = null
    // 接管广播（P4 复核）：活动客户端换人后，旧标签页必须立刻让出声音，
    // 否则两个标签页会同时出声。
    if (typeof d.activeClientId === 'string') {
      t.snapshot.activeClientId = d.activeClientId
    }
    if (isObserver(t.snapshot)) {
      t.pending = null
      t.lastPlay = null
      t.blocked = false
      t.bufferingIndex = null
      if (!d.playing) {
        // 停播后不留旧高亮（观察端只显示状态，不驱动声音）。
        t.currentParaIndex = null
        t.currentStart = null
        t.currentEnd = null
      }
      t.ensureEngine().stop()
      return
    }
    if (!d.playing) {
      t.bufferingIndex = null
      t.currentParaIndex = null
      t.currentStart = null
      t.currentEnd = null
      t.pending = null
      t.lastPlay = null
      t.blocked = false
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
    t.snapshot.playing = true
    t.snapshot.paused = false
    t.snapshot.chunkIndex = d.index
    t.snapshot.pendingPlayRequestId = d.playRequestId
    t.blocked = false
    if (isObserver(t.snapshot)) {
      // 观察端不认领指令、不起播：声音由活动标签页负责。
      t.pending = null
      t.lastPlay = null
      return
    }
    const identity = identityOf(d)
    t.pending = identity
    t.lastPlay = { identity, url: d.url, rate: d.rate }
    const engine = t.ensureEngine()
    // 快照恢复已经按同一请求起播：不要因为 SSE 的 play 事件重复从头播放。
    if (engine.currentIdentity?.playRequestId === identity.playRequestId) return
    void engine
      .play(identity, d.url, d.rate, t.snapshot.volume)
      .then((outcome: PlayOutcome) => {
        if (outcome === 'blocked') t.blocked = true
        if (outcome === 'failed' && !t.error) t.error = '音频播放失败'
      })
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
    // 刷新后在暂停态恢复：引擎里没有旧任务，按快照重建。
    t.syncEngine()
  },
  stop: (t) => {
    t.snapshot.playing = false
    t.snapshot.paused = false
    t.snapshot.pendingPlayRequestId = null
    t.bufferingIndex = null
    t.pending = null
    t.lastPlay = null
    t.blocked = false
    t.ensureEngine().stop()
  },
  playback_finished: (t) => {
    t.snapshot.playing = false
    t.snapshot.paused = false
    t.snapshot.pendingPlayRequestId = null
    t.bufferingIndex = null
    t.pending = null
    t.lastPlay = null
    t.blocked = false
    t.ensureEngine().stop()
  },
  chapter_finished: () => {
    // 服务端已自动装载下一章；客户端跟随刷新由 book store 处理。
  },
  playback_error: (t, d) => {
    t.snapshot.playing = false
    t.snapshot.pendingPlayRequestId = null
    t.error = d.message || '播放出错'
    t.blocked = false
    t.pending = null
    t.ensureEngine().stop()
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
    lastPlay: null,
    bufferingIndex: null,
    blocked: false,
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
    ensureEngine(): AudioEngine {
      if (!engineInstance) {
        const store = this
        engineInstance = new AudioEngine({
          onStarted: (identity) => {
            if (store.isCurrentIdentity(identity)) {
              void store.ackStarted(identity).catch(() => undefined)
            }
          },
          onEnded: (identity) => {
            if (store.isCurrentIdentity(identity)) {
              void store.ackEnded(identity).catch(() => undefined)
            }
          },
          onError: (identity, message) => {
            if (!store.isCurrentIdentity(identity)) return
            store.error = message
            void store.ackAudioError(identity, message).catch(() => undefined)
          },
          onBlocked: (identity) => {
            if (store.isCurrentIdentity(identity)) store.blocked = true
          },
        })
      }
      return engineInstance
    },

    isCurrentIdentity(identity: PlayIdentity): boolean {
      return this.pending?.playRequestId === identity.playRequestId
    },

    /** 应用服务端快照（断线重连/初始加载后对齐），并把实际 Audio 校正过去。 */
    align(snapshot: PlaybackSnapshot): void {
      this.snapshot = snapshot
      this.error = snapshot.error
      this.syncEngine()
    },

    identityFromSnapshot(): PlayIdentity | null {
      const snapshot = this.snapshot
      if (!snapshot.pendingPlayRequestId) return null
      return {
        sessionId: snapshot.sessionId,
        generation: snapshot.generation,
        playRequestId: snapshot.pendingPlayRequestId,
        // 恢复时不知道 audioChunkId；服务端允许空值，只校验其余三标识。
        audioChunkId: '',
        index: snapshot.chunkIndex,
      }
    },

    urlForSnapshot(): string | null {
      const snapshot = this.snapshot
      if (!snapshot.bookId || !snapshot.pendingPlayRequestId) return null
      return (
        `/api/audio/books/${snapshot.bookId}/chapters/` +
        `${snapshot.chapterIndex}/chunks/${snapshot.chunkIndex}` +
        `?playRequestId=${encodeURIComponent(snapshot.pendingPlayRequestId)}`
      )
    },

    /**
     * 快照 → 实际 Audio。三种情况：
     * 1. 未加载/未播放：停掉引擎；
     * 2. 暂停：暂停引擎（没有任务时保持静默，等 resume 再重建）；
     * 3. 播放中且有待确认指令：同一请求号则恢复/继续，否则按快照 URL 重建。
     */
    syncEngine(): void {
      const engine = this.ensureEngine()
      const snapshot = this.snapshot
      if (isObserver(snapshot)) {
        // 刷新/重连落在观察端：只对齐显示，不抢声音。
        engine.stop()
        this.pending = null
        this.lastPlay = null
        this.blocked = false
        return
      }
      if (!snapshot.loaded || !snapshot.playing) {
        engine.stop()
        this.blocked = false
        return
      }
      if (snapshot.paused) {
        engine.pause()
        return
      }
      const identity = this.identityFromSnapshot()
      if (!identity) return
      const current = engine.currentIdentity
      if (current && current.playRequestId === identity.playRequestId) {
        if (!engine.isPlaying && !this.blocked) engine.resume()
        return
      }
      const url = this.urlForSnapshot()
      if (!url) return
      this.pending = identity
      this.lastPlay = { identity, url, rate: snapshot.speed }
      void engine
        .play(identity, url, snapshot.speed, snapshot.volume)
        .then((outcome: PlayOutcome) => {
          if (outcome === 'blocked') this.blocked = true
        })
    },

    async refreshState(): Promise<void> {
      this.align(await apiGet<PlaybackSnapshot>('/playback/state'))
    },

    /** 断线重连 onopen：快照对齐。 */
    onReconnected(): void {
      this.connected = true
      void fetchPlaybackSnapshot()
        .then((snapshot) => this.align(snapshot))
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
        if (envelope.generation > this.snapshot.generation) this.snapshot.pendingPlayRequestId = null
        this.snapshot.generation = Math.max(
          this.snapshot.generation,
          envelope.generation,
        )
        this.snapshot.version = Math.max(this.snapshot.version, envelope.version)
        this.snapshot.sessionId = envelope.sessionId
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
        const snapshot = await apiPost<PlaybackSnapshot>('/playback/takeover', {
          clientId: getClientId(),
        })
        this.align(snapshot)
        useUiStore().notify('success', '已接管播放控制权')
      } catch (error) {
        this.reportCommandError(error)
      }
    },

    /** 浏览器拦截自动播放后，由用户手势恢复（同一任务，不重新起播）。 */
    async resumeBlocked(): Promise<void> {
      const outcome = await this.ensureEngine().resumeWithGesture()
      if (outcome === 'playing') {
        this.blocked = false
      } else if (outcome === 'failed') {
        this.blocked = true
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

    // ── 客户端 ack：票据来自产生回调的那次起播 ─────────────────
    ticketFrom(identity: PlayIdentity): Record<string, unknown> {
      return {
        sessionId: identity.sessionId,
        generation: identity.generation,
        playRequestId: identity.playRequestId,
        audioChunkId: identity.audioChunkId,
      }
    },

    async ackStarted(identity: PlayIdentity): Promise<void> {
      await apiPost<AckResult>('/playback/ack/chunk-started', {
        index: identity.index,
        ...this.ticketFrom(identity),
      })
    },

    async ackEnded(identity: PlayIdentity): Promise<void> {
      await apiPost<AckResult>('/playback/ack/chunk-ended', {
        index: identity.index,
        ...this.ticketFrom(identity),
      })
    },

    async ackAudioError(identity: PlayIdentity, message = ''): Promise<void> {
      await apiPost<AckResult>('/playback/ack/audio-error', {
        index: identity.index,
        message,
        ...this.ticketFrom(identity),
      })
    },
  },
})
