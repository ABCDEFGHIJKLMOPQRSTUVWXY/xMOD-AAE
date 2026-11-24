// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { AudioEngine } from './engine'
import type { PlayIdentity } from './engine'

class FakeAudio {
  src = ''
  volume = 1
  playbackRate = 1
  paused = true
  preload = ''
  playImpl: () => Promise<void> = () => Promise.resolve()
  private listeners: Record<string, Array<() => void>> = {}

  addEventListener(type: string, handler: () => void): void {
    ;(this.listeners[type] ||= []).push(handler)
  }

  play(): Promise<void> {
    this.paused = false
    return this.playImpl()
  }

  pause(): void {
    this.paused = true
  }

  load(): void {}

  removeAttribute(name: string): void {
    if (name === 'src') this.src = ''
  }

  emit(type: string): void {
    for (const handler of this.listeners[type] ?? []) handler()
  }
}

function identity(overrides: Partial<PlayIdentity> = {}): PlayIdentity {
  return {
    sessionId: 's1',
    generation: 2,
    playRequestId: 'req-1',
    audioChunkId: 'chunk-1',
    index: 3,
    ...overrides,
  }
}

function setup() {
  const audio = new FakeAudio()
  const started = vi.fn()
  const ended = vi.fn()
  const failed = vi.fn()
  const blocked = vi.fn()
  const engine = new AudioEngine(
    { onStarted: started, onEnded: ended, onError: failed, onBlocked: blocked },
    { createAudio: () => audio as unknown as HTMLAudioElement },
  )
  return { audio, engine, started, ended, failed, blocked }
}

describe('AudioEngine 播放标识', () => {
  it('emits onStarted once per play with the same identity', async () => {
    const { audio, engine, started } = setup()
    const result = await engine.play(identity(), '/audio/1.mp3', 1.2, 0.8)
    expect(result).toBe('playing')
    audio.emit('playing')
    audio.emit('playing')
    expect(started).toHaveBeenCalledTimes(1)
    expect(started.mock.calls[0][0]).toEqual(identity())
    expect(engine.currentIdentity).toEqual(identity())
    expect(engine.isPlaying).toBe(true)
  })

  it('reports ended and clears the current task', async () => {
    const { audio, engine, ended } = setup()
    await engine.play(identity(), '/audio/1.mp3', 1, 0.8)
    audio.emit('ended')
    expect(ended).toHaveBeenCalledWith(identity())
    expect(engine.currentIdentity).toBeNull()
  })

  it('surfaces autoplay blocking separately and recovers by gesture', async () => {
    const { audio, engine, blocked, started, failed } = setup()
    audio.playImpl = () => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
    const result = await engine.play(identity(), '/audio/1.mp3', 1, 0.8)
    expect(result).toBe('blocked')
    expect(blocked).toHaveBeenCalledWith(identity())
    expect(failed).not.toHaveBeenCalled()
    expect(engine.isBlocked).toBe(true)

    audio.playImpl = () => Promise.resolve()
    const resumed = await engine.resumeWithGesture()
    expect(resumed).toBe('playing')
    expect(engine.isBlocked).toBe(false)
    audio.emit('playing')
    expect(started).toHaveBeenCalledTimes(1)
  })

  it('does not let a superseded play failure impersonate the new task', async () => {
    const { audio, engine, blocked, failed } = setup()
    let rejectFirst!: (error: unknown) => void
    audio.playImpl = () => new Promise<void>((_resolve, reject) => {
      rejectFirst = reject
    })
    const first = engine.play(identity({ playRequestId: 'req-1' }), '/a.mp3', 1, 0.8)
    audio.playImpl = () => Promise.resolve()
    await engine.play(identity({ playRequestId: 'req-2' }), '/b.mp3', 1, 0.8)
    rejectFirst(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
    await first
    expect(blocked).not.toHaveBeenCalled()
    expect(failed).not.toHaveBeenCalled()
    expect(engine.currentIdentity?.playRequestId).toBe('req-2')
  })

  it('stop clears the identity and blocked flag', async () => {
    const { audio, engine } = setup()
    audio.playImpl = () => Promise.reject(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
    await engine.play(identity(), '/audio/1.mp3', 1, 0.8)
    expect(engine.isBlocked).toBe(true)
    engine.stop()
    expect(engine.currentIdentity).toBeNull()
    expect(engine.isBlocked).toBe(false)
  })
})
