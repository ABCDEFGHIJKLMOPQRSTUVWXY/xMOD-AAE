// SSE 事件流：连接 / 自动重连 / 就绪后拉取播放快照对齐。
//
// 事件名与 data 类型来自契约产物 EventPayloadMap（见 contract.gen.ts）：新增
// 事件必须先进后端 src/server/contracts/events.py。EventSource 不能带自定义
// 请求头，所以契约版本走查询参数 contract=。
// 断线重连后客户端应调用 GET /playback/state 快照对齐（见 player store）。
import { apiGet, getToken } from './client'
import type { EventName, EventPayloadMap, PlaybackSnapshot } from './types'
import { CONTRACT_VERSION } from './types'

export type EventHandler<K extends EventName> = (data: EventPayloadMap[K]) => void
export type EventHandlers = { [K in EventName]?: EventHandler<K> }

export interface EventSourceHandle {
  source: EventSource
  close: () => void
}

const EVENT_URL = '/api/events'

export interface EventStreamCallbacks {
  /** 连接建立（含自动重连成功）。 */
  onOpen?: () => void
  /** 连接断开（浏览器会自动重连；调用方据此降级轮询）。 */
  onError?: (event: Event) => void
}

export function openEventStream(
  handlers: EventHandlers,
  callbacks: EventStreamCallbacks = {},
): EventSourceHandle {
  const url = new URL(EVENT_URL, window.location.origin)
  url.searchParams.set('token', getToken())
  url.searchParams.set('contract', String(CONTRACT_VERSION))

  const es = new EventSource(url.toString())
  for (const [event, handler] of Object.entries(handlers)) {
    if (!handler) continue
    es.addEventListener(event, (evt: MessageEvent) => {
      let data: unknown = null
      try {
        const parsed = JSON.parse(evt.data)
        data = parsed && typeof parsed === 'object' ? parsed : null
      } catch {
        data = null
      }
      // 事件名 → 载荷类型已在 EventHandlers 上按 K 绑定；此处只是运行期分发。
      ;(handler as (value: unknown) => void)(data)
    })
  }
  es.onopen = () => callbacks.onOpen?.()
  es.onerror = (event: Event) => callbacks.onError?.(event)
  return { source: es, close: () => es.close() }
}

export async function fetchPlaybackSnapshot(): Promise<PlaybackSnapshot> {
  return apiGet<PlaybackSnapshot>('/playback/state')
}
