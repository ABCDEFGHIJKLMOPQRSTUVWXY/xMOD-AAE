// SSE 事件流：连接 / 自动重连 / 就绪后拉取播放快照对齐。
//
// 单用户本地服务：EventSource 对同一 URL 自动重连（URL 带 token 查询参数）。
// 断线重连后客户端应调用 GET /playback/state 快照对齐（见 player store）。
import { apiGet, getToken } from './client'
import type { PlaybackSnapshot } from './types'

export type EventName =
  | 'play'
  | 'buffering'
  | 'ready'
  | 'pause'
  | 'resume'
  | 'stop'
  | 'chunk_changed'
  | 'progress_updated'
  | 'state_changed'
  | 'playback_finished'
  | 'playback_error'
  | 'analysis_progress'
  | 'analysis_status'
  | 'analysis_done'
  | 'characters_updated'
  | 'chapters_changed'
  | 'settings_changed'

export type EventHandler = (data: Record<string, unknown> | null) => void

const EVENT_URL = '/api/events'

export interface EventSourceHandle {
  source: EventSource
  close: () => void
}

export function openEventStream(
  handlers: Partial<Record<EventName, EventHandler>>,
  onOpen?: () => void,
): EventSourceHandle {
  const url = new URL(EVENT_URL, window.location.origin)
  url.searchParams.set('token', getToken())

  const es = new EventSource(url.toString())
  for (const [event, handler] of Object.entries(handlers)) {
    if (!handler) continue
    es.addEventListener(event, (evt: MessageEvent) => {
      let data: Record<string, unknown> | null = null
      try {
        const parsed = JSON.parse(evt.data)
        data =
          parsed && typeof parsed === 'object' ? parsed : ({ value: parsed } as never)
      } catch {
        data = null
      }
      handler(data)
    })
  }
  es.onopen = () => onOpen?.()
  return { source: es, close: () => es.close() }
}

export async function fetchPlaybackSnapshot(): Promise<PlaybackSnapshot> {
  return apiGet<PlaybackSnapshot>('/playback/state')
}
