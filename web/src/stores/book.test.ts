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

import type { Character, MappingPendingItem } from '../api/types'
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
