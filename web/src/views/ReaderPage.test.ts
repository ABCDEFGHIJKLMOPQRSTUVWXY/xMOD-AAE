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

const bookState: any = reactive({
  view: chapterView() as ChapterView | null,
  viewChapterIndex: 0,
  chapters: { bookId: 'b1', totalChapters: 3, chapterIndex: 0, revisionId: 'rev-1', revisionKind: 'canonical', chapters: [{ index: 0, title: '第一章 归乡' }, { index: 1, title: '第二章' }] },
  characters: [] as Array<Record<string, unknown>>,
  mappingPending: [] as Array<Record<string, unknown>>,
  mappingLoading: false,
  mappingError: null as string | null,
  loadCharacters: vi.fn(async () => bookState.characters),
  loadMappingPending: vi.fn(async () => bookState.mappingPending),
  renameCharacter: vi.fn(async (id: number, name: string) => ({ id, name })),
  autoAssignCharacters: vi.fn(async () => ({ assigned: [], skipped: 0 })),
  updateCharacterVoice: vi.fn(async () => undefined),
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
  observing: false,
  snapshot: { chapterIndex: 0, bookId: 'b1', loaded: false, playing: false },
  load: vi.fn(async (bookId: string, chapterIndex: number) => {
    playerStub.snapshot.loaded = true
    playerStub.snapshot.bookId = bookId
    playerStub.snapshot.chapterIndex = chapterIndex
  }),
  stop: vi.fn(async () => undefined),
  seek: vi.fn(async () => undefined),
  play: vi.fn(async () => undefined),
}
const analysisStub = { running: false, reanalyze: vi.fn(async () => undefined) }
const uiStub = { notify: vi.fn(), reportError: vi.fn() }
const settingsStub = {
  loaded: true,
  drivers: [{ id: 'edge-tts', voiceCount: 2, defaultNarratorVoice: '' }],
  currentDriver: 'edge-tts',
  previewVoice: vi.fn(async () => ({
    chunkId: 'c1',
    url: '/api/audio/cache/c1',
    format: 'mp3',
    durationMs: 800,
    cached: false,
  })),
  driverVoices: vi.fn(async () => ({
    id: 'edge-tts',
    defaultNarratorVoice: '',
    voices: [],
  })),
  loadVoices: vi.fn(async () => undefined),
}

vi.mock('../stores/book', () => ({ useBookStore: () => bookState }))
vi.mock('../stores/player', () => ({ usePlayerStore: () => playerStub }))
vi.mock('../stores/analysis', () => ({ useAnalysisStore: () => analysisStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))
vi.mock('../stores/settings', () => ({ useSettingsStore: () => settingsStub }))
vi.mock('../api/client', () => ({
  withToken: (url: string) => url,
}))

import ReaderPage from './ReaderPage.vue'

beforeEach(() => {
  bookState.view = chapterView()
  bookState.viewChapterIndex = 0
  bookState.currentBook = { id: 'b1', chapterIndex: 0, chunkIndex: 1, revisionId: 'rev-1' }
  bookState.characters = [
    {
      id: 1,
      name: '张三',
      role_type: '主角',
      voice_id: 'zh-CN-XiaoxiaoNeural',
      driver: 'edge-tts',
      aliases: ['阿三'],
    },
  ]
  playerStub.observing = false
  playerStub.snapshot.loaded = false
  playerStub.snapshot.playing = false
  playerStub.snapshot.bookId = 'b1'
  playerStub.snapshot.chapterIndex = 0
  bookState.mappingPending = []
  bookState.loadMappingPending.mockClear()
  bookState.renameCharacter.mockClear()
  bookState.autoAssignCharacters.mockClear()
  bookState.selectChapter.mockClear()
  settingsStub.previewVoice.mockClear()
  playerStub.play.mockClear()
  playerStub.seek.mockClear()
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

  it('locates a pending mapping record by its coordinates', async () => {
    bookState.mappingPending = [
      {
        id: 3,
        kind: 'segment',
        fromRef: 'ch0:p2:s0|9',
        chapterIndex: 0,
        paraIndex: 2,
        spanIndex: 0,
        candidates: ['ch0:p2:s0'],
        reason: 'ambiguous',
        toRevisionId: 'rev-1',
        createdAt: null,
      },
    ]
    const wrapper = mount(ReaderPage)
    await flushPromises()
    expect(bookState.loadMappingPending).toHaveBeenCalledWith('rev-1')
    expect(wrapper.text()).toContain('待确认（1）')
    expect(wrapper.text()).toContain('多个候选')

    const locateButton = wrapper
      .find('.mapping-panel')
      .findAll('button')
      .find((button) => button.text() === '定位')
    await locateButton!.trigger('click')
    await flushPromises()

    expect(wrapper.findAll('.located').length).toBeGreaterThan(0)
    expect(uiStub.notify).toHaveBeenCalledWith('info', expect.stringContaining('已定位到'))
  })

  it('renames through the edit dialog and keeps the voice field', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()
    const renameButton = wrapper
      .findAll('button')
      .find((button) => button.text() === '改名')
    await renameButton!.trigger('click')
    await flushPromises()

    const nameInput = wrapper.get('#char-name')
    await nameInput.setValue('张三丰')
    const saveButton = wrapper
      .findAll('button')
      .find((button) => button.text() === '保存')
    await saveButton!.trigger('click')
    await flushPromises()

    expect(bookState.renameCharacter).toHaveBeenCalledWith(1, '张三丰')
  })

  it('previews a character voice without starting body playback', async () => {
    const wrapper = mount(ReaderPage)
    await flushPromises()
    const previewButton = wrapper
      .findAll('button')
      .find((button) => button.text() === '试听')
    await previewButton!.trigger('click')
    await flushPromises()

    expect(settingsStub.previewVoice).toHaveBeenCalledWith(
      expect.objectContaining({ voiceId: 'zh-CN-XiaoxiaoNeural' }),
    )
    expect(playerStub.play).not.toHaveBeenCalled()
  })

  it('loads the playback session for the current chapter before seeking', async () => {
    playerStub.snapshot.loaded = false
    playerStub.load.mockClear()
    playerStub.seek.mockClear()
    const wrapper = mount(ReaderPage)
    await flushPromises()
    expect(playerStub.load).toHaveBeenCalledWith('b1', 0)

    const span = wrapper
      .findAll('p.paragraph span')
      .find((node) => node.text().includes('走吧'))
    await span!.trigger('click')
    await flushPromises()
    expect(playerStub.seek).toHaveBeenCalled()
  })

  it('does not claim playback in an observing tab', async () => {
    playerStub.observing = true
    playerStub.load.mockClear()
    mount(ReaderPage)
    await flushPromises()
    expect(playerStub.load).not.toHaveBeenCalled()
  })

  it('follows the server chapter while playback is active', async () => {
    bookState.selectChapter.mockClear()
    playerStub.snapshot.loaded = true
    playerStub.snapshot.playing = true
    playerStub.snapshot.chapterIndex = 1
    const wrapper = mount(ReaderPage)
    await flushPromises()
    expect(bookState.selectChapter).toHaveBeenCalledWith(1, true)
    wrapper.unmount()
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
