// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChapterView } from '../api/types'

function chapterView(overrides: Partial<ChapterView> = {}): ChapterView {
  return {
    bookId: 'b1',
    chapterIndex: 0,
    title: '第一章 归乡',
    totalChapters: 3,
    revisionId: 'rev-1',
    revisionKind: 'canonical',
    paragraphs: [
      {
        paraIndex: 2,
        text: '他说：“走吧。”',
        segments: [
          { start: 0, end: 3, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
          { start: 3, end: 7, kind: 'dialogue', speaker: '张三', speakerId: 1, speakerSource: 'ai' },
        ],
      },
    ],
    chunks: [
      { index: 0, paraIndex: 2, start: 0, end: 7, text: '他说：“走吧。”', driver: 'edge-tts', voiceId: 'v1', voiceParams: null },
      { index: 1, paraIndex: 2, start: 3, end: 7, text: '“走吧。”', driver: 'edge-tts', voiceId: 'v2', voiceParams: null },
      { index: 2, paraIndex: 2, start: 3, end: 7, text: '“走吧。”', driver: 'edge-tts', voiceId: 'v2', voiceParams: null },
    ],
    ...overrides,
  }
}

const bookState = reactive({
  view: chapterView() as ChapterView | null,
  viewChapterIndex: 0,
  chapters: { bookId: 'b1', totalChapters: 3, chapterIndex: 0, revisionId: 'rev-1', revisionKind: 'canonical', chapters: [{ index: 0, title: '第一章 归乡' }, { index: 1, title: '第二章' }] },
  characters: [] as Array<Record<string, unknown>>,
  currentBook: { id: 'b1', chapterIndex: 0, chunkIndex: 1, revisionId: 'rev-1' } as Record<string, unknown> | undefined,
  currentBookId: 'b1' as string | null,
  selectChapter: vi.fn(async (index: number, _force = false): Promise<ChapterView> => {
    const nextView = chapterView({
      chapterIndex: index,
      title: index === 0 ? '第一章 归乡' : '第二章',
      revisionId: index === 1 ? 'rev-2' : 'rev-1',
      paragraphs: [
        {
          paraIndex: 0,
          text: '第二章的第一段。',
          segments: [
            { start: 0, end: 8, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
          ],
        },
      ],
    })
    bookState.view = nextView
    bookState.viewChapterIndex = index
    return nextView
  }),
  savePosition: vi.fn(async () => undefined),
  assignSegmentSpeaker: vi.fn(async () => undefined),
  resetCurrent: vi.fn(),
})
const playerStub = {
  currentParaIndex: null,
  currentStart: null,
  currentEnd: null,
  playing: false,
  loaded: false,
  bufferingIndex: null,
  snapshot: { chapterIndex: 0, bookId: 'b1' },
  stop: vi.fn(async () => undefined),
  seek: vi.fn(async () => undefined),
  play: vi.fn(async () => undefined),
}
const analysisStub = { running: false, reanalyze: vi.fn(async () => undefined) }
const uiStub = { notify: vi.fn(), reportError: vi.fn() }

vi.mock('../stores/book', () => ({ useBookStore: () => bookState }))
vi.mock('../stores/player', () => ({ usePlayerStore: () => playerStub }))
vi.mock('../stores/analysis', () => ({ useAnalysisStore: () => analysisStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))

import ReaderPage from './ReaderPage.vue'

beforeEach(() => {
  bookState.view = chapterView()
  bookState.viewChapterIndex = 0
  bookState.currentBook = { id: 'b1', chapterIndex: 0, chunkIndex: 1, revisionId: 'rev-1' }
  bookState.selectChapter.mockClear()
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
})

describe('ReaderPage 定位与进度恢复', () => {
  it('locates a segment by id and highlights it', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()

    await wrapper.get('.locate-input').setValue('ch0:p2:s0')
    await wrapper.get('.locate-input').trigger('keyup.enter')
    await flushPromises()

    expect(bookState.selectChapter).not.toHaveBeenCalled()
    const located = wrapper.findAll('.located')
    expect(located.length).toBeGreaterThan(0)
    expect(located.some((node) => node.text().includes('走吧'))).toBe(true)
    expect(uiStub.notify).toHaveBeenCalledWith('info', expect.stringContaining('已定位到'))
  })

  it('loads the target chapter before locating across chapters', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()

    await wrapper.get('.locate-input').setValue('ch1:p0:s-1')
    await wrapper.get('.locate-input').trigger('keyup.enter')
    await flushPromises()

    expect(bookState.selectChapter).toHaveBeenCalledWith(1, true)
    expect(bookState.view?.chapterIndex).toBe(1)
  })

  it('drops a locate request when the revision changed', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()

    // 第二章视图的 revision 变成 rev-2，但请求来自 rev-1。
    await wrapper.get('.locate-input').setValue('ch1:p0:s-1')
    await wrapper.get('.locate-input').trigger('keyup.enter')
    await flushPromises()

    expect(uiStub.notify).toHaveBeenCalledWith(
      'warning',
      expect.stringContaining('修订已变化'),
    )
    expect(wrapper.findAll('.located')).toHaveLength(0)
  })

  it('clears a previous highlight when the view reloads under a new revision', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()
    await wrapper.get('.locate-input').setValue('ch0:p2:s0')
    await wrapper.get('.locate-input').trigger('keyup.enter')
    await flushPromises()
    expect(wrapper.findAll('.located').length).toBeGreaterThan(0)

    // 同章内容被重新发布：view 换了 revision。
    bookState.view = chapterView({ revisionId: 'rev-9' })
    await nextTick()
    await flushPromises()

    expect(wrapper.findAll('.located')).toHaveLength(0)
    expect(uiStub.notify).toHaveBeenCalledWith(
      'warning',
      expect.stringContaining('已清除旧片段定位'),
    )
  })

  it('shows the saved reading position marker for the current chapter', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()
    expect(wrapper.text()).toContain('上次读到第 2 句')
    expect(wrapper.findAll('.resume').length).toBeGreaterThan(0)
  })

  it('rejects malformed segment ids without touching the view', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()
    await wrapper.get('.locate-input').setValue('nope')
    await wrapper.get('.locate-input').trigger('keyup.enter')
    await flushPromises()
    expect(bookState.selectChapter).not.toHaveBeenCalled()
    expect(uiStub.notify).toHaveBeenCalledWith('warning', expect.stringContaining('ch0:p3:s1'))
  })
})
