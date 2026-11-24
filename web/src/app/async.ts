// 统一的异步加载状态（P4-01）：idle → loading → ready/empty/error。
//
// 约定：
// - 页面只渲染这四种状态，不各自发明 loading/empty/error 文案；
// - 失败保留上一次 data（刷新失败时旧内容仍可读）；
// - useAsyncData 用单调序号丢弃迟到响应，避免快速切页时旧响应覆盖新状态。
import { shallowRef } from 'vue'
import type { Ref } from 'vue'
import { describeError } from './errors'
import type { ErrorInfo } from './errors'

export type AsyncPhase = 'idle' | 'loading' | 'ready' | 'empty' | 'error'

export interface AsyncSnapshot<T> {
  phase: AsyncPhase
  data: T | null
  error: ErrorInfo | null
  updatedAt: number | null
}

export type AsyncAction<T> =
  | { type: 'start' }
  | { type: 'success'; data: T; empty?: boolean }
  | { type: 'failure'; error: ErrorInfo }
  | { type: 'reset' }

export function idleSnapshot<T>(): AsyncSnapshot<T> {
  return { phase: 'idle', data: null, error: null, updatedAt: null }
}

/** 纯 reducer：测试直接断言状态迁移，不需要挂载组件。 */
export function asyncReducer<T>(
  state: AsyncSnapshot<T>,
  action: AsyncAction<T>,
  now: number = Date.now(),
): AsyncSnapshot<T> {
  switch (action.type) {
    case 'start':
      return { ...state, phase: 'loading', error: null }
    case 'success':
      return {
        phase: action.empty ? 'empty' : 'ready',
        data: action.data,
        error: null,
        updatedAt: now,
      }
    case 'failure':
      return { ...state, phase: 'error', error: action.error }
    case 'reset':
      return idleSnapshot<T>()
    default:
      return state
  }
}

export interface UseAsyncDataOptions<T> {
  /** 响应是否算「空」（例如空列表）——决定渲染空态而不是内容。 */
  isEmpty?: (data: T) => boolean
}

export interface UseAsyncData<T> {
  snapshot: Ref<AsyncSnapshot<T>> // shallowRef：不展开业务数据类型
  load: () => Promise<AsyncSnapshot<T>>
  reset: () => void
  /** 直接注入数据（SSE 推送时避免整页重拉）。 */
  setData: (data: T) => void
}

/** 把 loader 包成带状态机的加载器；重复调用以最后一次为准。 */
export function useAsyncData<T>(
  loader: () => Promise<T>,
  options: UseAsyncDataOptions<T> = {},
): UseAsyncData<T> {
  const snapshot = shallowRef<AsyncSnapshot<T>>(idleSnapshot<T>())
  let sequence = 0

  async function load(): Promise<AsyncSnapshot<T>> {
    const token = ++sequence
    snapshot.value = asyncReducer(snapshot.value, { type: 'start' })
    try {
      const data = await loader()
      if (token !== sequence) return snapshot.value
      snapshot.value = asyncReducer(snapshot.value, {
        type: 'success',
        data,
        empty: options.isEmpty ? options.isEmpty(data) : false,
      })
    } catch (error) {
      if (token !== sequence) return snapshot.value
      snapshot.value = asyncReducer(snapshot.value, {
        type: 'failure',
        error: describeError(error),
      })
    }
    return snapshot.value
  }

  function reset(): void {
    sequence += 1
    snapshot.value = asyncReducer(snapshot.value, { type: 'reset' })
  }

  function setData(data: T): void {
    sequence += 1
    snapshot.value = asyncReducer(snapshot.value, {
      type: 'success',
      data,
      empty: options.isEmpty ? options.isEmpty(data) : false,
    })
  }

  return { snapshot, load, reset, setData }
}
