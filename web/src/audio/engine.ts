// HTMLAudio 顺序播放引擎。
//
// 消费服务端 `play` 事件（url/rate），本地真实起播/自然结束/出错时回注
// ack（chunk-started/chunk-ended/audio-error）。playbackRate 即服务端
// speed；暂停/继续/停止由 `play` 之外的事件驱动。generation 号防陈旧
// 资源事件（seek/快速切句）误报。
import { getToken } from '../api/client'

export interface EngineHooks {
  onStarted: (index: number) => void
  onEnded: (index: number) => void
  onError: (index: number, message: string) => void
}

interface PlayTask {
  index: number
  gen: number
}

function withToken(url: string): string {
  const u = new URL(url, window.location.origin)
  u.searchParams.set('token', getToken())
  return u.toString()
}

export class AudioEngine {
  private audio: HTMLAudioElement | null = null
  private hooks: EngineHooks
  private task: PlayTask | null = null
  private gen = 0
  private startedGen = -1
  private volume = 0.8

  constructor(hooks: EngineHooks) {
    this.hooks = hooks
  }

  private ensure(): HTMLAudioElement {
    if (this.audio) return this.audio
    const audio = new Audio()
    audio.preload = 'auto'
    audio.volume = this.volume

    audio.addEventListener('playing', () => {
      const task = this.task
      if (task && task.gen !== this.startedGen) {
        this.startedGen = task.gen
        this.hooks.onStarted(task.index)
      }
    })

    audio.addEventListener('ended', () => {
      const task = this.task
      this.task = null
      if (task) this.hooks.onEnded(task.index)
    })

    audio.addEventListener('error', () => {
      const task = this.task
      if (task) this.hooks.onError(task.index, '音频加载或播放失败')
    })

    this.audio = audio
    return audio
  }

  /** 请求播放某 chunk（服务端已确认音频就绪）。 */
  play(index: number, url: string, rate: number, volume: number): void {
    const audio = this.ensure()
    const gen = ++this.gen
    this.task = { index, gen }
    this.volume = volume
    audio.volume = volume
    audio.playbackRate = rate
    audio.src = withToken(url)
    audio.play().catch(() => {
      this.hooks.onError(index, '自动播放被浏览器拦截，请点击页面任意处后重试')
    })
  }

  pause(): void {
    if (this.audio && !this.audio.paused) this.audio.pause()
  }

  resume(): void {
    if (this.audio) {
      void this.audio.play().catch(() => undefined)
    }
  }

  setRate(rate: number): void {
    if (this.audio) this.audio.playbackRate = rate
  }

  stop(): void {
    this.gen++
    this.task = null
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
}
