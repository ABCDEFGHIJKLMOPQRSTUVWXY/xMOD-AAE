// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const playerStub = vi.hoisted(() => ({
  playing: false,
  paused: false,
  observing: false,
  blocked: false,
  error: null as string | null,
  loaded: true,
  bufferingIndex: null as number | null,
  snapshot: { chunkIndex: 2, totalChunks: 10, speed: 1, volume: 0.8 },
  prev: vi.fn(),
  next: vi.fn(),
  stop: vi.fn(),
  play: vi.fn(),
  pause: vi.fn(),
  setSpeed: vi.fn(),
  setVolume: vi.fn(),
  takeover: vi.fn(),
  resumeBlocked: vi.fn(),
}))

vi.mock('../stores/player', () => ({ usePlayerStore: () => playerStub }))

import ControlBar from './ControlBar.vue'

beforeEach(() => {
  playerStub.observing = false
  playerStub.blocked = false
  playerStub.error = null
  playerStub.takeover.mockClear()
  playerStub.resumeBlocked.mockClear()
  playerStub.play.mockClear()
  playerStub.pause.mockClear()
})

describe('ControlBar P4-07', () => {
  it('shows observing state with a takeover button and disables transport', async () => {
    playerStub.observing = true
    const wrapper = mount(ControlBar)
    expect(wrapper.text()).toContain('另一标签页正在控制播放')
    const takeover = wrapper
      .findAll('button')
      .find((node) => node.text() === '接管播放')!
    await takeover.trigger('click')
    expect(playerStub.takeover).toHaveBeenCalled()
    const main = wrapper.get('button.main')
    expect((main.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('offers gesture recovery when autoplay was blocked', async () => {
    playerStub.blocked = true
    const wrapper = mount(ControlBar)
    expect(wrapper.text()).toContain('浏览器拦截了自动播放')
    const resume = wrapper
      .findAll('button')
      .find((node) => node.text() === '继续播放')!
    await resume.trigger('click')
    expect(playerStub.resumeBlocked).toHaveBeenCalled()
  })

  it('offers retry after a playback error', async () => {
    playerStub.error = '音频加载失败'
    const wrapper = mount(ControlBar)
    expect(wrapper.text()).toContain('音频加载失败')
    const retry = wrapper
      .findAll('button')
      .find((node) => node.text() === '重试')!
    await retry.trigger('click')
    expect(playerStub.play).toHaveBeenCalled()
  })
})
