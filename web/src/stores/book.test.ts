import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
  upload: vi.fn(),
}))

vi.mock('../api/client', () => ({
  apiGet: api.get,
  apiPost: api.post,
  apiPut: api.put,
  apiDelete: api.del,
  apiUpload: api.upload,
}))

import type { ChapterView, Character, MappingPendingItem } from '../api/types'
import { useBookStore } from './book'

beforeEach(() => {
  setActivePinia(createPinia())
  api.get.mockReset()
  api.post.mockReset()
  api.put.mockReset()
})

describe('book store P4-06 actions', () => {
  it('loads mapping pending for the current book and revision', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    api.get.mockResolvedValueOnce([{ id: 1, kind: 'segment' }])
    const items = await store.loadMappingPending('rev-9')
    expect(api.get).toHaveBeenCalledWith('/books/b1/mapping-pending?revisionId=rev-9')
    expect(items).toHaveLength(1)
    expect(store.mappingLoading).toBe(false)
    expect(store.mappingError).toBeNull()
  })

  it('keeps the error visible and clears the list on failure', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    store.mappingPending = [{ id: 1 } as unknown as MappingPendingItem]
    api.get.mockRejectedValueOnce(new Error('网络错误'))
    await store.loadMappingPending(null)
    expect(store.mappingPending).toEqual([])
    expect(store.mappingError).toBe('网络错误')
  })

  it('renames a character and replaces the list entry', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    store.characters = [{ id: 1, name: '张三' } as unknown as Character]
    api.put.mockResolvedValueOnce({ id: 1, name: '张三丰', voice_id: 'v1' })
    const updated = await store.renameCharacter(1, '张三丰')
    expect(api.put).toHaveBeenCalledWith('/books/b1/characters/1/name', {
      name: '张三丰',
    })
    expect(updated.name).toBe('张三丰')
    expect(store.characters[0].name).toBe('张三丰')
  })

  it('auto-assigns and reloads characters', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    api.post.mockResolvedValueOnce({ assigned: [{ characterId: 1, voiceId: 'v1' }], skipped: 2 })
    api.get.mockResolvedValueOnce([{ id: 1, voice_id: 'v1' }])
    const result = await store.autoAssignCharacters()
    expect(api.post).toHaveBeenCalledWith('/books/b1/characters/auto-assign')
    expect(result.assigned).toHaveLength(1)
    expect(store.characters[0].voice_id).toBe('v1')
  })
})
describe('book store 章节请求（P4 复核）', () => {
  const chapter = (index: number) =>
    ({ bookId: 'b1', chapterIndex: index, paragraphs: [], chunks: [] }) as unknown as ChapterView

  it('same-chapter requests in flight are merged (续章不重复请求同一章)', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    let release!: (value: ChapterView) => void
    api.get.mockImplementationOnce(() => new Promise((resolve) => { release = resolve }))

    const first = store.selectChapter(2, true)
    const second = store.selectChapter(2, true)
    expect(api.get).toHaveBeenCalledTimes(1)

    release(chapter(2))
    const [a, b] = await Promise.all([first, second])
    expect(a.chapterIndex).toBe(2)
    expect(b.chapterIndex).toBe(2)
    expect(store.view?.chapterIndex).toBe(2)
  })

  it('a late response for an older chapter cannot overwrite the newer view', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    const pending: Array<(value: ChapterView) => void> = []
    api.get.mockImplementation(() => new Promise((resolve) => { pending.push(resolve) }))

    const older = store.selectChapter(1)
    const newer = store.selectChapter(2)
    pending[1](chapter(2))
    await newer
    pending[0](chapter(1))
    await older

    expect(store.view?.chapterIndex).toBe(2)
    expect(store.viewChapterIndex).toBe(2)
  })


  it('同一章重复点击返回在途请求，而不是上一章的旧视图', async () => {
    const store = useBookStore()
    store.currentBookId = 'b1'
    store.viewChapterIndex = 1
    store.view = chapter(1)
    let release!: (value: ChapterView) => void
    api.get.mockImplementationOnce(() => new Promise((resolve) => { release = resolve }))

    const first = store.selectChapter(2)
    const again = store.selectChapter(2) // 同一章仍在途
    expect(api.get).toHaveBeenCalledTimes(1)

    release(chapter(2))
    const [a, b] = await Promise.all([first, again])
    expect(a.chapterIndex).toBe(2)
    expect(b.chapterIndex).toBe(2)
    expect(store.view?.chapterIndex).toBe(2)
  })

  it('opening another book while the list request is in flight does not mix books', async () => {
    const store = useBookStore()
    let releaseFirst!: (value: unknown) => void
    api.get
      .mockImplementationOnce(() => new Promise((resolve) => { releaseFirst = resolve }))
      .mockResolvedValueOnce({ bookId: 'b2', chapters: [{ index: 0, title: '二' }], chapterIndex: 0, totalChapters: 1 })
      .mockResolvedValueOnce(chapter(0))
      .mockResolvedValueOnce([])

    const firstOpen = store.openBook('b1')
    const secondOpen = store.openBook('b2')
    releaseFirst({ bookId: 'b1', chapters: [], chapterIndex: 0, totalChapters: 0 })
    await Promise.all([firstOpen, secondOpen])

    expect(store.currentBookId).toBe('b2')
    expect(store.chapters?.bookId).toBe('b2')
  })
})
