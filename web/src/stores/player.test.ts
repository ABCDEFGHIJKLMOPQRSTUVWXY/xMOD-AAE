import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import type { PlaybackSnapshot } from '../api/types'
import type { PlayIdentity } from '../audio/engine'

const engineState = vi.hoisted(() => ({
  hooks: null as null | Record<string, (identity: PlayIdentity, message?: string) => void>,
  play: vi.fn(),
  stop: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  setVolume: vi.fn(),
  setRate: vi.fn(),
  resumeWithGesture: vi.fn(),
  currentIdentity: null as PlayIdentity | null,
  isPlaying: false,
}))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))

vi.mock('../audio/engine', () => ({
  AudioEngine: class {
    constructor(hooks: typeof engineState.hooks) {
      engineState.hooks = hooks
    }
    play = engineState.play
    stop = engineState.stop
    pause = engineState.pause
    resume = engineState.resume
    setVolume = engineState.setVolume
    setRate = engineState.setRate
    resumeWithGesture = engineState.resumeWithGesture
    get currentIdentity() {
      return engineState.currentIdentity
    }
    get isPlaying() {
      return engineState.isPlaying
    }
  },
}))
vi.mock('../api/client', () => ({
  apiGet: api.get,
  apiPost: api.post,
  getClientId: () => 'client-1',
}))
vi.mock('../api/sse', () => ({ fetchPlaybackSnapshot: vi.fn() }))

async function freshStore() {
  vi.resetModules()
  setActivePinia(createPinia())
  const module = await import('./player')
  return module.usePlayerStore()
}

function snapshot(overrides: Partial<PlaybackSnapshot> = {}): PlaybackSnapshot {
  return {
    loaded: true,
    sessionId: 's1',
    generation: 2,
    version: 10,
    activeClientId: 'client-1',
    pendingPlayRequestId: 'req-1',
    bookId: 'b1',
    chapterIndex: 0,
    chapterTitle: '第一章',
    chunkIndex: 3,
    totalChunks: 8,
    playing: true,
    paused: false,
    waiting: null,
    speed: 1.2,
    volume: 0.8,
    error: null,
    ...overrides,
  }
}

function playEvent(overrides: Record<string, unknown> = {}) {
  return {
    sessionId: 's1',
    generation: 2,
    version: 11,
    index: 3,
    url: '/api/audio/books/b1/chapters/0/chunks/3',
    rate: 1.2,
    playRequestId: 'req-1',
    audioChunkId: 'chunk-3',
    ...overrides,
  }
}

beforeEach(() => {
  engineState.hooks = null
  engineState.play.mockReset().mockResolvedValue('playing')
  engineState.stop.mockReset()
  engineState.pause.mockReset()
  engineState.resume.mockReset()
  engineState.setVolume.mockReset()
  engineState.setRate.mockReset()
  engineState.resumeWithGesture.mockReset()
  engineState.currentIdentity = null
  engineState.isPlaying = false
  api.get.mockReset()
  api.post.mockReset().mockResolvedValue({ ok: true, applied: true, reason: '', version: 1 })
})

describe('player store 播放标识与 ACK', () => {
  it('plays with the event identity and ACKs only that identity', async () => {
    const store = await freshStore()
    store.applyEvent('play', playEvent())
    expect(engineState.play).toHaveBeenCalledWith(
      expect.objectContaining({ playRequestId: 'req-1', audioChunkId: 'chunk-3' }),
      '/api/audio/books/b1/chapters/0/chunks/3',
      1.2,
      0.8,
    )
    expect(store.pending?.playRequestId).toBe('req-1')
    expect(store.snapshot.pendingPlayRequestId).toBe('req-1')

    engineState.hooks!.onStarted({
      sessionId: 's1',
      generation: 2,
      playRequestId: 'req-1',
      audioChunkId: 'chunk-3',
      index: 3,
    })
    await Promise.resolve()
    expect(api.post).toHaveBeenCalledWith(
      '/playback/ack/chunk-started',
      expect.objectContaining({
        index: 3,
        playRequestId: 'req-1',
        audioChunkId: 'chunk-3',
      }),
    )
  })

  it('does not restart audio when the snapshot already started the same request', async () => {
    const store = await freshStore()
    engineState.currentIdentity = {
      sessionId: 's1',
      generation: 2,
      playRequestId: 'req-1',
      audioChunkId: '',
      index: 3,
    }
    store.applyEvent('play', playEvent())
    expect(engineState.play).not.toHaveBeenCalled()
    expect(store.pending?.playRequestId).toBe('req-1')
  })

  it('drops callbacks from an old resource after a new play', async () => {
    const store = await freshStore()
    store.applyEvent('play', playEvent({ playRequestId: 'req-old' }))
    store.applyEvent(
      'play',
      playEvent({ playRequestId: 'req-new', version: 12, index: 4, audioChunkId: 'chunk-4' }),
    )
    engineState.hooks!.onEnded({
      sessionId: 's1',
      generation: 2,
      playRequestId: 'req-old',
      audioChunkId: 'chunk-3',
      index: 3,
    })
    await Promise.resolve()
    expect(api.post).not.toHaveBeenCalled()
    expect(store.pending?.playRequestId).toBe('req-new')
  })

  it('marks blocked playback and clears it after a gesture resume', async () => {
    const store = await freshStore()
    engineState.play.mockResolvedValueOnce('blocked')
    store.applyEvent('play', playEvent())
    await Promise.resolve()
    expect(store.blocked).toBe(true)

    engineState.resumeWithGesture.mockResolvedValueOnce('playing')
    await store.resumeBlocked()
    expect(engineState.resumeWithGesture).toHaveBeenCalled()
    expect(store.blocked).toBe(false)
  })
})

describe('player store 快照恢复', () => {
  it('follows chapter identity from SSE before the next audio starts', async () => {
    const store = await freshStore()
    store.align(snapshot())
    store.applyEvent('state_changed', {
      sessionId: 's1', generation: 3, version: 14, playing: true, paused: false,
      bookId: 'b1', chapterIndex: 1, chapterTitle: '第二章', chunkIndex: 0, totalChunks: 5,
    })
    expect(store.snapshot).toMatchObject({
      chapterIndex: 1, chapterTitle: '第二章', chunkIndex: 0, totalChunks: 5,
      pendingPlayRequestId: null,
    })
  })

  it('rebuilds the actual audio from a playing snapshot after reload', async () => {
    const store = await freshStore()
    store.align(snapshot())
    expect(engineState.play).toHaveBeenCalledWith(
      expect.objectContaining({ playRequestId: 'req-1', index: 3, audioChunkId: '' }),
      '/api/audio/books/b1/chapters/0/chunks/3?playRequestId=req-1',
      1.2,
      0.8,
    )
    expect(store.pending?.playRequestId).toBe('req-1')
  })

  it('pauses instead of restarting when the snapshot is paused', async () => {
    const store = await freshStore()
    store.align(snapshot({ paused: true }))
    expect(engineState.play).not.toHaveBeenCalled()
    expect(engineState.pause).toHaveBeenCalled()
  })

  it('stops the engine when the snapshot is not playing', async () => {
    const store = await freshStore()
    store.align(snapshot({ playing: false }))
    expect(engineState.stop).toHaveBeenCalled()
  })

  it('resumes an existing task when the request id matches', async () => {
    const store = await freshStore()
    engineState.currentIdentity = {
      sessionId: 's1',
      generation: 2,
      playRequestId: 'req-1',
      audioChunkId: 'chunk-3',
      index: 3,
    }
    engineState.isPlaying = false
    store.align(snapshot())
    expect(engineState.resume).toHaveBeenCalled()
    expect(engineState.play).not.toHaveBeenCalled()
  })

  it('takes over control with the current client id and replays from the snapshot', async () => {
    const store = await freshStore()
    api.post.mockResolvedValueOnce(
      snapshot({ activeClientId: 'client-1', pendingPlayRequestId: 'req-9', version: 15 }),
    )
    await store.takeover()
    expect(api.post).toHaveBeenCalledWith('/playback/takeover', { clientId: 'client-1' })
    expect(engineState.play).toHaveBeenCalled()
    expect(store.snapshot.activeClientId).toBe('client-1')
  })
})
describe('player store 单活动标签页（P4 复核）', () => {
  it('观察端不会依据快照起播（刷新落在第二标签页时不抢声音）', async () => {
    const store = await freshStore()
    store.align(snapshot({ activeClientId: 'other-tab' }))
    expect(engineState.play).not.toHaveBeenCalled()
    expect(engineState.stop).toHaveBeenCalled()
    expect(store.observing).toBe(true)
  })

  it('观察端忽略 play 指令，不认领、不起播', async () => {
    const store = await freshStore()
    store.align(snapshot({ activeClientId: 'other-tab' }))
    engineState.play.mockClear()
    store.applyEvent('play', playEvent({ version: 21, playRequestId: 'req-2' }))
    expect(engineState.play).not.toHaveBeenCalled()
    expect(store.pending).toBeNull()
  })

  it('被接管后收到 state_changed 广播：停止本地音频并转入观察态', async () => {
    const store = await freshStore()
    store.align(snapshot()) // 自己是活动客户端 → 起播
    expect(engineState.play).toHaveBeenCalled()
    engineState.play.mockClear()
    engineState.stop.mockClear()

    store.applyEvent('state_changed', {
      sessionId: 's1',
      generation: 3,
      version: 30,
      playing: true,
      paused: false,
      activeClientId: 'other-tab',
    })

    expect(engineState.stop).toHaveBeenCalled()
    expect(engineState.play).not.toHaveBeenCalled()
    expect(store.snapshot.activeClientId).toBe('other-tab')
    expect(store.observing).toBe(true)
  })
})
