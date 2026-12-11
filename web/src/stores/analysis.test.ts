import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { AnalysisStartResponse, AnalysisStatus } from '../api/types'
import { createPinia, setActivePinia } from 'pinia'

const uiStub = vi.hoisted(() => ({
  sseConnected: false,
  notify: vi.fn(),
  reportError: vi.fn(),
}))
const apiStub = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))

vi.mock('./ui', () => ({ useUiStore: () => uiStub }))
vi.mock('../api/client', () => ({ apiGet: apiStub.get, apiPost: apiStub.post }))

import { useAnalysisStore } from './analysis'

beforeEach(() => {
  setActivePinia(createPinia())
  uiStub.sseConnected = false
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
  apiStub.get.mockReset()
  apiStub.post.mockReset()
  vi.useRealTimers()
})

describe('analysis store status merging', () => {
  const accepted: AnalysisStartResponse = {
    state: 'running', phase: 'queued', jobId: 'job-b', bookId: 'b1', kind: 'reanalyze',
  }

  it('keeps live progress when the start response or an older refresh arrives late', async () => {
    const store = useAnalysisStore()
    let finishRefresh!: (status: AnalysisStatus) => void
    apiStub.get.mockReturnValueOnce(new Promise<AnalysisStatus>((resolve) => { finishRefresh = resolve }))
    const refreshing = store.refresh()
    store.applyStatus({ ...accepted, phase: 'running', current: 0, total: 5 })
    store.applyProgress({ jobId: 'job-b', bookId: 'b1', current: 2, total: 5, message: '已完成两块' })
    store.adopt(accepted)
    finishRefresh({ state: 'idle' })
    await refreshing
    expect(store.status).toMatchObject({ phase: 'running', current: 2, total: 5, message: '已完成两块' })
  })

  it('clears the previous task counts and error on a new start', () => {
    const store = useAnalysisStore()
    store.status = { state: 'failed', phase: 'failed', jobId: 'job-a', current: 50, total: 80, error: '前一次失败' }
    store.adopt(accepted)
    expect(store.status).toEqual(accepted)
  })

  it('accepts progress for the current job only', () => {
    const store = useAnalysisStore()
    store.status = { state: 'running', phase: 'running', jobId: 'job-a', current: 0, total: 10 }
    expect(
      store.applyProgress({ jobId: 'job-a', bookId: 'b1', current: 2, total: 10, message: '块 2' }),
    ).toBe(true)
    expect(store.status.current).toBe(2)
    expect(
      store.applyProgress({ jobId: 'job-old', bookId: 'b1', current: 9, total: 10, message: '' }),
    ).toBe(false)
    expect(store.status.current).toBe(2)
  })

  it('drops terminal events from an old job', () => {
    const store = useAnalysisStore()
    store.status = { state: 'running', phase: 'running', jobId: 'job-a' }
    expect(
      store.applyStatus({ state: 'failed', phase: 'failed', jobId: 'job-old' }),
    ).toBe(false)
    expect(store.status.jobId).toBe('job-a')
  })

  it('keeps cancelling distinct from cancelled', () => {
    const store = useAnalysisStore()
    store.status = { state: 'running', phase: 'running', jobId: 'job-a' }
    store.applyStatus({
      state: 'running',
      phase: 'cancelling',
      jobId: 'job-a',
      cancelling: true,
    })
    expect(store.cancelling).toBe(true)
    expect(store.terminal).toBe(false)
    expect(store.running).toBe(true)
  })
})

describe('analysis polling fallback', () => {
  it('only starts polling when the SSE channel is down', () => {
    const setInterval = vi.fn(() => 1)
    const clearInterval = vi.fn()
    vi.stubGlobal('window', { setInterval, clearInterval })
    const store = useAnalysisStore()

    uiStub.sseConnected = true
    store.fallbackToPolling()
    expect(store.polling).toBe(false)

    uiStub.sseConnected = false
    store.fallbackToPolling()
    expect(store.polling).toBe(true)
    expect(setInterval).toHaveBeenCalled()

    store.stopPolling()
    expect(store.polling).toBe(false)
    expect(clearInterval).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('cancels through the API and reports failure', async () => {
    const store = useAnalysisStore()
    apiStub.post.mockResolvedValueOnce({ state: 'running', phase: 'cancelling', jobId: 'job-a' })
    const status = await store.cancel()
    expect(status.phase).toBe('cancelling')

    apiStub.post.mockRejectedValueOnce(new Error('断线'))
    await store.cancel()
    expect(uiStub.reportError).toHaveBeenCalled()
  })
})
