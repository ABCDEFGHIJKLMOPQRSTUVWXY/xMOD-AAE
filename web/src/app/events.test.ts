import { describe, expect, it, vi } from 'vitest'
import type { AnalysisStatus, AnalysisStatusEvent, PlaybackSnapshot } from '../api/types'
import {
  asVersioned,
  isForeignBookEvent,
  isStalePlaybackEvent,
  mergeAnalysisStatus,
  routeEvent,
} from './events'
import type { RouterTargets } from './events'

function snapshot(overrides: Partial<PlaybackSnapshot> = {}): PlaybackSnapshot {
  return {
    loaded: true,
    sessionId: 's1',
    generation: 2,
    version: 10,
    activeClientId: 'client-1',
    pendingPlayRequestId: null,
    bookId: 'b1',
    chapterIndex: 0,
    chapterTitle: '第一章',
    chunkIndex: 3,
    totalChunks: 5,
    playing: true,
    paused: false,
    waiting: null,
    speed: 1,
    volume: 0.8,
    error: null,
    ...overrides,
  }
}

interface Harness {
  targets: RouterTargets
  applied: Array<[string, unknown]>
  notify: ReturnType<typeof vi.fn>
  playerSnapshot: PlaybackSnapshot
}

function harness(status: AnalysisStatus = { state: 'running', phase: 'running', jobId: 'job-new' }): Harness {
  const applied: Array<[string, unknown]> = []
  const notify = vi.fn()
  const playerSnapshot = snapshot()
  const targets: RouterTargets = {
    player: {
      snapshot: playerSnapshot,
      applyEvent: (event, data) => {
        applied.push([event, data])
      },
      refreshState: vi.fn(),
    },
    analysis: {
      status,
      applyStatus: (event: AnalysisStatusEvent) =>
        mergeAnalysisStatus(status, event) !== null,
      applyProgress: (event) =>
        !status.jobId || status.jobId === event.jobId,
      applyDone: vi.fn(),
    },
    book: {
      currentBookId: 'b1',
      onCharactersUpdated: vi.fn(),
      onChaptersChanged: vi.fn(),
      onChapterFinished: vi.fn(),
    },
    settings: { markStale: vi.fn() },
    ui: { notify },
  }
  return { targets, applied, notify, playerSnapshot }
}

describe('asVersioned', () => {
  it('requires a full envelope and rejects partial payloads', () => {
    expect(asVersioned({ sessionId: 's', generation: 1, version: 2 })).toEqual({
      sessionId: 's',
      generation: 1,
      version: 2,
    })
    expect(asVersioned({ sessionId: 's', generation: 1 })).toBeNull()
    expect(asVersioned({ generation: 1, version: 2 })).toBeNull()
    expect(asVersioned(null)).toBeNull()
    expect(asVersioned('text')).toBeNull()
  })
})

describe('isStalePlaybackEvent', () => {
  it('drops older generations and non-increasing versions', () => {
    const current = snapshot()
    expect(isStalePlaybackEvent(current, { sessionId: 's1', generation: 1, version: 99 })).toBe(true)
    expect(isStalePlaybackEvent(current, { sessionId: 's1', generation: 2, version: 10 })).toBe(true)
    expect(isStalePlaybackEvent(current, { sessionId: 's1', generation: 2, version: 11 })).toBe(false)
    expect(isStalePlaybackEvent(current, { sessionId: 's1', generation: 3, version: 1 })).toBe(false)
  })

  it('accepts initial events before a snapshot is loaded', () => {
    const blank = snapshot({ loaded: false, version: 0, generation: 0 })
    expect(isStalePlaybackEvent(blank, { sessionId: 's1', generation: 1, version: 1 })).toBe(false)
  })
})

describe('isForeignBookEvent', () => {
  it('filters other books only when one is open', () => {
    expect(isForeignBookEvent('b2', 'b1')).toBe(true)
    expect(isForeignBookEvent('b1', 'b1')).toBe(false)
    expect(isForeignBookEvent('b2', null)).toBe(false)
    expect(isForeignBookEvent(null, 'b1')).toBe(false)
  })
})

describe('mergeAnalysisStatus', () => {
  const running: AnalysisStatus = { state: 'running', phase: 'running', jobId: 'job-a' }

  it('applies events for the current job', () => {
    const merged = mergeAnalysisStatus(running, {
      state: 'running',
      phase: 'running',
      jobId: 'job-a',
      current: 3,
      total: 10,
    })
    expect(merged?.current).toBe(3)
  })

  it('drops terminal events from an older job', () => {
    expect(
      mergeAnalysisStatus(running, {
        state: 'failed',
        phase: 'failed',
        jobId: 'job-old',
      }),
    ).toBeNull()
  })

  it('adopts an active event with a new job id (single execution slot)', () => {
    const merged = mergeAnalysisStatus(running, {
      state: 'running',
      phase: 'running',
      jobId: 'job-b',
    })
    expect(merged?.jobId).toBe('job-b')
  })

  it('never pulls a terminal job back to running', () => {
    const completed: AnalysisStatus = {
      state: 'done',
      phase: 'completed',
      jobId: 'job-a',
      resultCount: 5,
    }
    expect(
      mergeAnalysisStatus(completed, {
        state: 'running',
        phase: 'running',
        jobId: 'job-a',
      }),
    ).toBeNull()
    expect(
      mergeAnalysisStatus(completed, {
        state: 'done',
        phase: 'completed',
        jobId: 'job-a',
        resultCount: 6,
      })?.resultCount,
    ).toBe(6)
  })

  it('ignores missing payloads', () => {
    expect(mergeAnalysisStatus(running, null)).toBeNull()
  })
})

describe('routeEvent', () => {
  it('ignores unknown event names and malformed payloads', () => {
    const h = harness()
    expect(routeEvent('unknown_future_event', { hello: 1 }, h.targets)).toBe('ignored')
    expect(routeEvent('play', { index: 1 }, h.targets)).toBe('ignored')
    expect(h.applied).toHaveLength(0)
  })

  it('drops stale playback events before they reach the store', () => {
    const h = harness()
    const stale = {
      sessionId: 's1',
      generation: 2,
      version: 9,
      index: 1,
      paraIndex: 0,
      start: 0,
      end: 5,
    }
    expect(routeEvent('chunk_changed', stale, h.targets)).toBe('ignored')
    expect(h.applied).toHaveLength(0)

    const fresh = { ...stale, version: 11 }
    expect(routeEvent('chunk_changed', fresh, h.targets)).toBe('handled')
    expect(h.applied[0][0]).toBe('chunk_changed')
  })

  it('filters book-scoped events by entity', () => {
    const h = harness()
    expect(routeEvent('characters_updated', { bookId: 'b2' }, h.targets)).toBe('ignored')
    expect(h.targets.book.onCharactersUpdated).not.toHaveBeenCalled()
    expect(routeEvent('characters_updated', { bookId: 'b1' }, h.targets)).toBe('handled')
    expect(h.targets.book.onCharactersUpdated).toHaveBeenCalledWith('b1')

    expect(routeEvent('chapters_changed', { bookId: 'b2', chapterIndex: 3 }, h.targets)).toBe('ignored')
    expect(routeEvent('chapters_changed', { bookId: 'b1', chapterIndex: 3 }, h.targets)).toBe('handled')
    expect(h.targets.book.onChaptersChanged).toHaveBeenCalledWith('b1', 3)
  })

  it('ignores analysis events for an old job', () => {
    const h = harness()
    expect(
      routeEvent(
        'analysis_status',
        { state: 'failed', phase: 'failed', jobId: 'job-old' },
        h.targets,
      ),
    ).toBe('ignored')
    expect(
      routeEvent(
        'analysis_progress',
        { jobId: 'job-old', bookId: 'b1', current: 1, total: 2, message: '' },
        h.targets,
      ),
    ).toBe('ignored')
  })

  it('notifies plan invalidation and refreshes the snapshot', () => {
    const h = harness()
    const result = routeEvent(
      'playback_plan_invalidated',
      { reason: 'tts_driver', keys: ['tts_driver'] },
      h.targets,
    )
    expect(result).toBe('handled')
    expect(h.notify).toHaveBeenCalledWith('info', expect.stringContaining('tts_driver'))
    expect(h.targets.player.refreshState).toHaveBeenCalled()
  })

  it('routes settings changes as a staleness mark', () => {
    const h = harness()
    expect(routeEvent('settings_changed', null, h.targets)).toBe('handled')
    expect(h.targets.settings.markStale).toHaveBeenCalled()
  })
})
