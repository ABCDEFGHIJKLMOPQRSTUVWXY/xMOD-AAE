// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'
import { getClientId } from './client'
import { CONTRACT_VERSION } from './types'
import { getToken, withToken } from './client'

describe('媒体 URL（<audio src> 不能带请求头）', () => {
  beforeEach(() => {
    localStorage.clear()
    localStorage.setItem('xmod-aae.token', 'tok-123')
  })

  it("同时带 token 与契约版本：缺 contract 会被版本守卫 409，媒体直接无法播放", () => {
    const parsed = new URL(withToken('/api/audio/cache/abc'), 'http://local')
    expect(parsed.pathname).toBe('/api/audio/cache/abc')
    expect(parsed.searchParams.get('token')).toBe('tok-123')
    expect(parsed.searchParams.get('contract')).toBe(String(CONTRACT_VERSION))
  })

  it("空 token 也照样带上，不发 undefined", () => {
    localStorage.clear()
    const parsed = new URL(withToken('/api/audio/cache/abc'), 'http://local')
    expect(parsed.searchParams.get('token')).toBe('')
    expect(getToken()).toBe('')
  })
})

const KEY = 'xmod-aae.client-id'

describe('标签页标识（单活动标签页的前提）', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
  })

  it('存在 sessionStorage（按标签页隔离），不再写 localStorage', () => {
    const id = getClientId()
    expect(id).toMatch(/^[0-9a-f]{16}$/)
    expect(sessionStorage.getItem(KEY)).toBe(id)
    expect(localStorage.getItem(KEY)).toBeNull()
  })

  it('同一标签页刷新后保持同一个 id（刷新不丢播放控制权）', () => {
    const id = getClientId()
    expect(getClientId()).toBe(id)
  })

  it('两个标签页拿到不同 id（旧实现共用 localStorage 会同时出声）', () => {
    const first = getClientId()
    // 新标签页：sessionStorage 是空的
    sessionStorage.clear()
    const second = getClientId()
    expect(second).not.toBe(first)
  })

  it('清掉旧版本遗留的 localStorage id，避免继续被当成同一客户端', () => {
    localStorage.setItem(KEY, 'legacy-shared-id')
    const id = getClientId()
    expect(id).not.toBe('legacy-shared-id')
    expect(localStorage.getItem(KEY)).toBeNull()
  })
})
