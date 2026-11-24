import { describe, expect, it, vi } from 'vitest'
import { asyncReducer, idleSnapshot, useAsyncData } from './async'
import type { AsyncSnapshot } from './async'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('asyncReducer', () => {
  it('walks idle → loading → ready and records data', () => {
    let state: AsyncSnapshot<string> = idleSnapshot<string>()
    expect(state.phase).toBe('idle')
    state = asyncReducer(state, { type: 'start' })
    expect(state.phase).toBe('loading')
    state = asyncReducer(state, { type: 'success', data: 'ok' }, 123)
    expect(state.phase).toBe('ready')
    expect(state.data).toBe('ok')
    expect(state.updatedAt).toBe(123)
    expect(state.error).toBeNull()
  })

  it('marks empty results and keeps data on failure', () => {
    let state: AsyncSnapshot<string[]> = idleSnapshot<string[]>()
    state = asyncReducer(state, { type: 'success', data: [], empty: true })
    expect(state.phase).toBe('empty')
    state = asyncReducer(state, { type: 'start' })
    state = asyncReducer(state, {
      type: 'failure',
      error: {
        code: 'internal',
        kind: 'internal',
        title: '服务内部错误',
        message: 'boom',
        retryable: true,
        entityId: null,
        status: 500,
      },
    })
    expect(state.phase).toBe('error')
    expect(state.data).toEqual([])
    expect(state.error?.message).toBe('boom')
  })

  it('reset returns to idle', () => {
    let state: AsyncSnapshot<number> = idleSnapshot<number>()
    state = asyncReducer(state, { type: 'success', data: 1 })
    state = asyncReducer(state, { type: 'reset' })
    expect(state).toEqual(idleSnapshot<number>())
  })
})

describe('useAsyncData', () => {
  it('loads data and toggles empty by predicate', async () => {
    const data = useAsyncData(async () => [1, 2, 3], { isEmpty: (rows) => rows.length === 0 })
    await data.load()
    expect(data.snapshot.value.phase).toBe('ready')
    expect(data.snapshot.value.data).toEqual([1, 2, 3])

    const empty = useAsyncData(async () => [] as number[], { isEmpty: (rows) => rows.length === 0 })
    await empty.load()
    expect(empty.snapshot.value.phase).toBe('empty')
  })

  it('ignores a late failure after a newer load wins', async () => {
    const first = deferred<string>()
    const second = deferred<string>()
    const loader = vi
      .fn<() => Promise<string>>()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
    const data = useAsyncData(loader)

    const firstLoad = data.load()
    const secondLoad = data.load()
    second.resolve('new')
    await secondLoad
    first.reject(new Error('迟到失败'))
    await firstLoad

    expect(data.snapshot.value.phase).toBe('ready')
    expect(data.snapshot.value.data).toBe('new')
    expect(data.snapshot.value.error).toBeNull()
  })

  it('records described errors and supports direct data injection', async () => {
    const data = useAsyncData<string>(async () => {
      throw new Error('加载失败')
    })
    await data.load()
    expect(data.snapshot.value.phase).toBe('error')
    expect(data.snapshot.value.error?.message).toBe('加载失败')

    data.setData('injected')
    expect(data.snapshot.value.phase).toBe('ready')
    expect(data.snapshot.value.data).toBe('injected')
  })
})
