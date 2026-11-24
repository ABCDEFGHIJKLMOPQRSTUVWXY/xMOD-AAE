// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const analysisStub = vi.hoisted(() => ({
  status: { state: 'idle' } as Record<string, unknown>,
  cancelling: false,
  running: false,
  refresh: vi.fn(async () => undefined),
  start: vi.fn(async () => undefined),
  cancel: vi.fn(async () => undefined),
  stopPolling: vi.fn(),
}))
const bookStub = vi.hoisted(() => ({
  books: [
    {
      id: 'b1',
      title: '测试书',
      filepath: 'D:/b1.txt',
      chapterIndex: 0,
      chunkIndex: 0,
      revisionKind: 'canonical',
      sourceMissing: false,
      analysisState: null,
    },
  ],
  currentBookId: null as string | null,
  loadBooks: vi.fn(async () => undefined),
}))
const settingsStub = vi.hoisted(() => ({
  values: { budget_tokens: '12000' } as Record<string, string>,
  load: vi.fn(async () => undefined),
}))
const uiStub = vi.hoisted(() => ({
  notify: vi.fn(),
  reportError: vi.fn(),
}))

vi.mock('../stores/analysis', () => ({ useAnalysisStore: () => analysisStub }))
vi.mock('../stores/book', () => ({ useBookStore: () => bookStub }))
vi.mock('../stores/settings', () => ({ useSettingsStore: () => settingsStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))

import TasksPage from './TasksPage.vue'

beforeEach(() => {
  analysisStub.status = { state: 'idle' }
  analysisStub.cancelling = false
  analysisStub.refresh.mockClear()
  analysisStub.start.mockClear()
  analysisStub.cancel.mockClear()
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
})

describe('TasksPage', () => {
  it('shows idle state and can start a full analysis', async () => {
    const wrapper = mount(TasksPage)
    await flushPromises()
    expect(wrapper.text()).toContain('当前没有分析任务')

    const start = wrapper
      .findAll('button')
      .find((button) => button.text().includes('开始全量分析'))
    expect(start).toBeTruthy()
    await start!.trigger('click')
    await flushPromises()
    expect(analysisStub.start).toHaveBeenCalledWith('b1')
  })

  it('shows cancelling distinctly and disables the cancel button', async () => {
    analysisStub.status = {
      state: 'running',
      phase: 'cancelling',
      jobId: 'job-12345678',
      bookId: 'b1',
      kind: 'full',
      current: 2,
      total: 10,
      message: '块 2',
      cancelling: true,
    }
    analysisStub.cancelling = true
    const wrapper = mount(TasksPage)
    await flushPromises()

    expect(wrapper.text()).toContain('取消中')
    expect(wrapper.text()).toContain('等待当前块')
    const cancel = wrapper
      .findAll('button')
      .find((button) => button.text().includes('取消中'))
    expect(cancel).toBeTruthy()
    expect((cancel!.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('offers continue for interrupted jobs and links to the real book', async () => {
    analysisStub.status = {
      state: 'interrupted',
      phase: 'interrupted',
      jobId: 'job-dead',
      bookId: 'b1',
      kind: 'full',
      interrupted: true,
    }
    const wrapper = mount(TasksPage)
    await flushPromises()

    expect(wrapper.text()).toContain('已中断')
    const continueButton = wrapper
      .findAll('button')
      .find((button) => button.text() === '继续分析')
    expect(continueButton).toBeTruthy()
    await continueButton!.trigger('click')
    await flushPromises()
    expect(analysisStub.start).toHaveBeenCalledWith('b1')

    const openButton = wrapper
      .findAll('button')
      .find((button) => button.text() === '打开阅读')
    await openButton!.trigger('click')
    expect(wrapper.emitted('open-book')?.[0]).toEqual(['b1'])
  })

  it('explains partial completion and keeps the continue entry', async () => {
    analysisStub.status = {
      state: 'done',
      phase: 'partial',
      jobId: 'job-partial',
      bookId: 'b1',
      kind: 'full',
      resultCount: 3,
    }
    const wrapper = mount(TasksPage)
    await flushPromises()
    expect(wrapper.text()).toContain('部分完成')
    expect(wrapper.text()).toContain('stale')
    expect(
      wrapper.findAll('button').some((button) => button.text() === '继续分析'),
    ).toBe(true)
  })
})
