// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'

const bookStub = vi.hoisted(() => ({
  books: [] as Array<Record<string, unknown>>,
  loading: false,
  currentBookId: null as string | null,
  loadBooks: vi.fn(async () => undefined),
  importBook: vi.fn(),
  removeBook: vi.fn(),
}))
const uiStub = vi.hoisted(() => ({
  notify: vi.fn(),
  reportError: vi.fn(),
  dismiss: vi.fn(),
}))
const playerStub = vi.hoisted(() => ({
  snapshot: { bookId: null as string | null },
  stop: vi.fn(async () => undefined),
}))

vi.mock('../stores/book', () => ({ useBookStore: () => bookStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))
vi.mock('../stores/player', () => ({ usePlayerStore: () => playerStub }))

import Bookshelf from './Bookshelf.vue'

function book(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'b1',
    title: '测试小说',
    filepath: 'D:/books/b1.txt',
    chapterIndex: 2,
    chunkIndex: 0,
    createdAt: null,
    revisionId: 'rev-1',
    revisionKind: 'canonical',
    sourceMissing: false,
    analysisState: 'completed',
    ...overrides,
  }
}

beforeEach(() => {
  bookStub.books = []
  bookStub.loadBooks.mockClear()
  bookStub.importBook.mockReset()
  bookStub.removeBook.mockReset()
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
  playerStub.stop.mockClear()
  vi.stubGlobal('confirm', vi.fn(() => true))
})

describe('Bookshelf', () => {
  it('shows the empty state after loading', async () => {
    const wrapper = mount(Bookshelf)
    await flushPromises()
    expect(bookStub.loadBooks).toHaveBeenCalled()
    expect(wrapper.text()).toContain('书架为空')
  })

  it('renders reading/analysis status chips', async () => {
    bookStub.books = [
      book(),
      book({
        id: 'b2',
        title: '失败的书',
        revisionKind: 'legacy',
        sourceMissing: true,
        analysisState: 'failed',
      }),
      book({ id: 'b3', title: '没分析过的书', analysisState: null }),
    ]
    const wrapper = mount(Bookshelf)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('规范修订')
    expect(text).toContain('已分析')
    expect(text).toContain('第 3 章')
    expect(text).toContain('旧修订')
    expect(text).toContain('分析失败')
    expect(text).toContain('原文件缺失')
    expect(text).toContain('未分析')
  })

  it('reports delete conflicts as warnings instead of success', async () => {
    bookStub.books = [book()]
    bookStub.removeBook.mockRejectedValue(
      new ApiError(409, {
        code: 'conflict',
        message: '该书正在分析，请先取消分析再删除',
        retryable: false,
      }),
    )
    const wrapper = mount(Bookshelf)
    await flushPromises()

    await wrapper.get('button.delete').trigger('click')
    await flushPromises()

    expect(bookStub.removeBook).toHaveBeenCalledWith('b1')
    expect(uiStub.notify).toHaveBeenCalledWith(
      'warning',
      '该书正在分析，请先取消分析再删除',
    )
    expect(uiStub.notify).not.toHaveBeenCalledWith(
      'success',
      expect.stringContaining('已删除'),
    )
  })

  it('imports a txt file and rejects empty/non-txt files locally', async () => {
    const wrapper = mount(Bookshelf)
    await flushPromises()
    bookStub.importBook.mockResolvedValue(book({ title: '新书' }))

    const input = wrapper.get('input[type="file"]')
    const goodFile = new File(['hello'], '新书.txt', { type: 'text/plain' })
    Object.defineProperty(input.element, 'files', { value: [goodFile], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(bookStub.importBook).toHaveBeenCalledWith(goodFile)
    expect(uiStub.notify).toHaveBeenCalledWith('success', expect.stringContaining('已导入'))

    uiStub.notify.mockClear()
    const emptyFile = new File([], '空.txt', { type: 'text/plain' })
    Object.defineProperty(input.element, 'files', { value: [emptyFile], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(bookStub.importBook).toHaveBeenCalledTimes(1)
    expect(uiStub.notify).toHaveBeenCalledWith('warning', expect.stringContaining('空'))

    const wrong = new File(['x'], 'note.pdf', { type: 'application/pdf' })
    Object.defineProperty(input.element, 'files', { value: [wrong], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(uiStub.notify).toHaveBeenCalledWith('warning', expect.stringContaining('txt'))
  })
})
