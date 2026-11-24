// HTMLAudio 顺序播放引擎（P4-07）。
//
// 每次起播都带服务端下发的四标识（session/generation/playRequestId/audioChunkId）。
// 回调只回传**产生它的那次起播**的标识，上层据此决定是否 ACK；被浏览器拦截的
// 自动播放单独上报（onBlocked），由用户手势恢复，不把拦截误报成音频失败。
import { withToken } from '../api/client'

export interface PlayIdentity {
  sessionId: string
  generation: number
  playRequestId: string
  audioChunkId: string
  index: number
}

export type PlayOutcome = 'playing' | 'blocked' | 'failed'

export interface EngineHooks {
  onStarted: (identity: PlayIdentity) => void
  onEnded: (identity: PlayIdentity) => void
  onError: (identity: PlayIdentity, message: string) => void
  onBlocked: (identity: PlayIdentity) => void
}

export interface AudioEngineOptions {
  /** 测试注入：默认 new Audio()。 */
  createAudio?: () => HTMLAudioElement
}

interface PlayTask extends PlayIdentity {
  gen: number
  url: string
  rate: number
  started: boolean
}

function isBlockedError(error: unknown): boolean {
  const name = (error as { name?: string } | null)?.name
  return name === 'NotAllowedError' || name === 'AbortError'
}

export class AudioEngine {
  private audio: HTMLAudioElement | null = null
  private hooks: EngineHooks
  private options: AudioEngineOptions
  private task: PlayTask | null = null
  private gen = 0
  private volume = 0.8
  private blocked = false

  constructor(hooks: EngineHooks, options: AudioEngineOptions = {}) {
    this.hooks = hooks
    this.options = options
  }

  private ensure(): HTMLAudioElement {
    if (this.audio) return this.audio
    const audio = this.options.createAudio ? this.options.createAudio() : new Audio()
    audio.preload = 'auto'
    audio.volume = this.volume
    audio.addEventListener('playing', () => this.handlePlaying())
    audio.addEventListener('ended', () => this.handleEnded())
    audio.addEventListener('error', () => this.handleError())
    this.audio = audio
    return audio
  }

  private identityOf(task: PlayTask): PlayIdentity {
    return {
      sessionId: task.sessionId,
      generation: task.generation,
      playRequestId: task.playRequestId,
      audioChunkId: task.audioChunkId,
      index: task.index,
    }
  }

  private handlePlaying(): void {
    const task = this.task
    if (!task || task.started) return
    task.started = true
    this.blocked = false
    this.hooks.onStarted(this.identityOf(task))
  }

  private handleEnded(): void {
    const task = this.task
    if (!task) return
    this.task = null
    this.hooks.onEnded(this.identityOf(task))
  }

  private handleError(): void {
    const task = this.task
    if (!task) return
    this.hooks.onError(this.identityOf(task), '音频加载或播放失败')
  }

  /** 请求播放某 chunk（服务端已确认音频就绪）；回调携带本次起播标识。 */
  play(
    identity: PlayIdentity,
    url: string,
    rate: number,
    volume: number,
  ): Promise<PlayOutcome> {
    const audio = this.ensure()
    const task: PlayTask = {
      ...identity,
      gen: ++this.gen,
      url,
      rate,
      started: false,
    }
    this.task = task
    this.blocked = false
    this.volume = volume
    audio.volume = volume
    audio.playbackRate = rate
    audio.src = withToken(url)

    let attempt: Promise<void> | undefined
    try {
      attempt = audio.play()
    } catch {
      attempt = undefined
    }
    if (!attempt || typeof attempt.then !== 'function') {
      return Promise.resolve('playing')
    }
    return attempt.then(
      () => 'playing',
      (error: unknown) => {
        // 已换成新任务：旧任务的失败不得冒充当前任务。
        if (this.task !== task) return 'failed'
        if (isBlockedError(error)) {
          this.blocked = true
          this.hooks.onBlocked(this.identityOf(task))
          return 'blocked'
        }
        this.hooks.onError(this.identityOf(task), '音频加载或播放失败')
        return 'failed'
      },
    )
  }

  /** 用户手势恢复被拦截的自动播放（同一任务，不重新起播）。 */
  resumeWithGesture(): Promise<PlayOutcome> {
    const task = this.task
    const audio = this.audio
    if (!task || !audio) return Promise.resolve('failed')
    let attempt: Promise<void> | undefined
    try {
      attempt = audio.play()
    } catch {
      attempt = undefined
    }
    if (!attempt || typeof attempt.then !== 'function') {
      this.blocked = false
      return Promise.resolve('playing')
    }
    return attempt.then(
      () => {
        this.blocked = false
        return 'playing'
      },
      () => 'failed',
    )
  }

  pause(): void {
    if (this.audio && !this.audio.paused) this.audio.pause()
  }

  resume(): void {
    if (!this.audio) return
    void this.audio.play().catch(() => undefined)
  }

  setRate(rate: number): void {
    if (this.audio) this.audio.playbackRate = rate
  }

  stop(): void {
    this.gen += 1
    this.task = null
    this.blocked = false
    if (this.audio) {
      this.audio.pause()
      this.audio.removeAttribute('src')
      this.audio.load()
    }
  }

  setVolume(volume: number): void {
    this.volume = volume
    if (this.audio) this.audio.volume = volume
  }

  get currentIdentity(): PlayIdentity | null {
    return this.task ? this.identityOf(this.task) : null
  }

  get isPlaying(): boolean {
    return !!this.task && !!this.audio && !this.audio.paused
  }

  get isBlocked(): boolean {
    return this.blocked
  }
}
