// SSE 事件路由与陈旧过滤（P4-01）。
//
// 分工：
// - api/sse.ts 只负责连接与按事件名分发；
// - 本模块决定「这条事件该不该进 store」：播放事件按 generation/version 丢弃
//   陈旧载荷，书籍事件按 bookId 过滤他书，任务事件按 jobId 丢弃旧任务终态；
// - store 不再各自猜测事件新旧，未知事件名与畸形载荷一律忽略（不破坏状态）。
import type {
  AnalysisStatus,
  AnalysisStatusEvent,
  EventPayloadMap,
  PlaybackSnapshot,
} from '../api/types'
import type { PlaybackEventName } from '../stores/player'

export type RouterResult = 'handled' | 'ignored'

export interface PlaybackEventTarget {
  snapshot: PlaybackSnapshot
  applyEvent<K extends PlaybackEventName>(event: K, data: EventPayloadMap[K]): void
  refreshState?: () => void
}

export interface AnalysisTarget {
  status: AnalysisStatus
  /** 返回是否被接受（jobId/终态规则由 mergeAnalysisStatus 决定）。 */
  applyStatus(event: AnalysisStatusEvent): boolean
  applyProgress(event: EventPayloadMap['analysis_progress']): boolean
  applyDone(event: EventPayloadMap['analysis_done']): void
}

export interface BookTarget {
  currentBookId: string | null
  onCharactersUpdated(bookId: string): void
  onChaptersChanged(bookId: string, chapterIndex: number | null): void
  onChapterFinished(): void
}

export interface SettingsTarget {
  /** 设置页数据可能过期（服务端广播 settings_changed）。 */
  markStale(): void
}

export interface UiTarget {
  notify(level: 'info' | 'success' | 'warning' | 'error', message: string): void
}

export interface RouterTargets {
  player: PlaybackEventTarget
  analysis: AnalysisTarget
  book: BookTarget
  settings: SettingsTarget
  ui: UiTarget
}

interface VersionedEvent {
  sessionId: string
  generation: number
  version: number
}

const TERMINAL_PHASES = new Set([
  'completed',
  'partial',
  'failed',
  'cancelled',
  'interrupted',
])

const ACTIVE_PHASES = new Set(['queued', 'running', 'cancelling'])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** 带信封的播放事件（play/chunk_changed/state_changed/...）；无信封返回 null。 */
export function asVersioned(data: unknown): VersionedEvent | null {
  if (!isRecord(data)) return null
  const generation = data.generation
  const version = data.version
  if (typeof data.sessionId !== 'string') return null
  if (typeof generation !== 'number' || typeof version !== 'number') return null
  return { sessionId: data.sessionId, generation, version }
}

/** 陈旧载荷：旧代次，或同代次里版本不高于已应用版本。 */
export function isStalePlaybackEvent(
  snapshot: PlaybackSnapshot,
  event: VersionedEvent,
): boolean {
  if (!snapshot.loaded && snapshot.version === 0) return false
  if (event.generation < snapshot.generation) return true
  if (event.generation === snapshot.generation && event.version <= snapshot.version) {
    return true
  }
  return false
}

/** 事件属于别的书：当前已打开某书时，他书事件一律不进当前视图。 */
export function isForeignBookEvent(
  eventBookId: string | null | undefined,
  currentBookId: string | null,
): boolean {
  if (!currentBookId || !eventBookId) return false
  return eventBookId !== currentBookId
}

/**
 * 合并任务状态事件；返回 null 表示丢弃。
 *
 * 规则（契约 §5）：
 * 1. 旧 job 的终态事件不得覆盖新任务；
 * 2. 同一 job 已到终态后，迟到的运行期事件不得把它拉回 running；
 * 3. 没有 jobId 的过渡事件按字段合并（旧服务端兼容）。
 */
export function mergeAnalysisStatus(
  current: AnalysisStatus,
  event: AnalysisStatusEvent | null,
): AnalysisStatus | null {
  if (!event || !event.state) return null
  const currentJob = current.jobId ?? null
  const eventJob = event.jobId ?? null
  const eventPhase = String(event.phase ?? '')
  const currentPhase = String(current.phase ?? '')
  if (eventJob && currentJob && eventJob !== currentJob) {
    if (TERMINAL_PHASES.has(eventPhase)) return null
    return { ...event }
  }
  if (eventJob && eventJob === currentJob) {
    if (TERMINAL_PHASES.has(currentPhase) && ACTIVE_PHASES.has(eventPhase)) {
      return null
    }
    if (
      (eventPhase === 'queued' && currentPhase === 'running') ||
      (currentPhase === 'cancelling' && ['queued', 'running'].includes(eventPhase))
    ) return null
  }
  const merged = { ...current, ...event }
  if (eventJob && eventJob === currentJob && (event.current ?? 0) < (current.current ?? 0)) {
    merged.current = current.current
    merged.total = current.total
    if (ACTIVE_PHASES.has(eventPhase)) merged.message = current.message
  }
  return merged
}

function playbackGate(
  targets: RouterTargets,
  data: unknown,
): VersionedEvent | null {
  const envelope = asVersioned(data)
  if (!envelope) return null
  if (isStalePlaybackEvent(targets.player.snapshot, envelope)) return null
  return envelope
}

function asPlayback<K extends PlaybackEventName>(
  targets: RouterTargets,
  name: K,
  data: unknown,
): void {
  targets.player.applyEvent(name, data as EventPayloadMap[K])
}

/** 按事件名路由一条 SSE 事件；未知事件与畸形载荷返回 'ignored'。 */
export function routeEvent(
  name: string,
  data: unknown,
  targets: RouterTargets,
): RouterResult {
  switch (name) {
    case 'state_changed': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (typeof rec.playing !== 'boolean' || typeof rec.paused !== 'boolean') {
        return 'ignored'
      }
      asPlayback(targets, 'state_changed', data)
      return 'handled'
    }
    case 'chunk_changed': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (typeof rec.index !== 'number') return 'ignored'
      asPlayback(targets, 'chunk_changed', data)
      return 'handled'
    }
    case 'progress_updated': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (typeof rec.index !== 'number' || typeof rec.total !== 'number') {
        return 'ignored'
      }
      asPlayback(targets, 'progress_updated', data)
      return 'handled'
    }
    case 'play': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (
        typeof rec.index !== 'number' ||
        typeof rec.url !== 'string' ||
        typeof rec.playRequestId !== 'string'
      ) {
        return 'ignored'
      }
      asPlayback(targets, 'play', data)
      return 'handled'
    }
    case 'buffering':
    case 'ready': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (typeof rec.index !== 'number') return 'ignored'
      asPlayback(targets, name, data)
      return 'handled'
    }
    case 'pause':
    case 'resume':
    case 'stop':
    case 'playback_finished': {
      // 契约里这些事件不带信封（payload=null）：无法做版本过滤，只能接受。
      asPlayback(targets, name, null)
      return 'handled'
    }
    case 'playback_error': {
      if (!playbackGate(targets, data)) return 'ignored'
      const rec = data as Record<string, unknown>
      if (typeof rec.message !== 'string') return 'ignored'
      asPlayback(targets, 'playback_error', data)
      targets.ui.notify('error', rec.message)
      return 'handled'
    }
    case 'chapter_finished': {
      targets.book.onChapterFinished()
      return 'handled'
    }
    case 'analysis_status': {
      if (!isRecord(data) || typeof data.state !== 'string') return 'ignored'
      const applied = targets.analysis.applyStatus(
        data as unknown as AnalysisStatusEvent,
      )
      return applied ? 'handled' : 'ignored'
    }
    case 'analysis_progress': {
      if (!isRecord(data) || typeof data.jobId !== 'string') return 'ignored'
      return targets.analysis.applyProgress(data as unknown as EventPayloadMap['analysis_progress'])
        ? 'handled'
        : 'ignored'
    }
    case 'analysis_done': {
      if (!isRecord(data) || typeof data.jobId !== 'string') return 'ignored'
      targets.analysis.applyDone(data as unknown as EventPayloadMap['analysis_done'])
      return 'handled'
    }
    case 'characters_updated': {
      if (!isRecord(data) || typeof data.bookId !== 'string') return 'ignored'
      if (isForeignBookEvent(data.bookId, targets.book.currentBookId)) return 'ignored'
      targets.book.onCharactersUpdated(data.bookId)
      return 'handled'
    }
    case 'chapters_changed': {
      if (!isRecord(data) || typeof data.bookId !== 'string') return 'ignored'
      if (isForeignBookEvent(data.bookId, targets.book.currentBookId)) return 'ignored'
      const chapterIndex = typeof data.chapterIndex === 'number' ? data.chapterIndex : null
      targets.book.onChaptersChanged(data.bookId, chapterIndex)
      return 'handled'
    }
    case 'settings_changed': {
      targets.settings.markStale()
      return 'handled'
    }
    case 'playback_plan_invalidated': {
      const rec = isRecord(data) ? data : {}
      const reason = typeof rec.reason === 'string' ? rec.reason : '配置变化'
      targets.ui.notify('info', `播放参数已变化（${reason}）：重新播放将使用新设置`)
      targets.player.refreshState?.()
      return 'handled'
    }
    default:
      // 未知事件（前向兼容样本 sse_unknown_event）：忽略，不改任何 store。
      return 'ignored'
  }
}

/** 事件名 → 是否为播放域事件（App 用不到时才需要）。 */
export function isPlaybackEventName(name: string): name is PlaybackEventName {
  return (
    name === 'play' ||
    name === 'buffering' ||
    name === 'ready' ||
    name === 'pause' ||
    name === 'resume' ||
    name === 'stop' ||
    name === 'playback_finished' ||
    name === 'chapter_finished' ||
    name === 'chunk_changed' ||
    name === 'progress_updated' ||
    name === 'state_changed' ||
    name === 'playback_error'
  )
}
