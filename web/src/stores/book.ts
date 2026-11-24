// 书籍/章节/角色 store（书架 ↔ 阅读三栏）。
import { defineStore } from 'pinia'
import { apiDelete, apiGet, apiPost, apiPut, apiUpload } from '../api/client'
import type {
  AutoAssignResult,
  Book,
  ChapterListResponse,
  ChapterView,
  Character,
  MappingPendingItem,
} from '../api/types'

interface BookState {
  books: Book[]
  loading: boolean
  currentBookId: string | null
  chapters: ChapterListResponse | null
  view: ChapterView | null
  viewChapterIndex: number
  characters: Character[]
  mappingPending: MappingPendingItem[]
  mappingLoading: boolean
  mappingError: string | null
}

export const useBookStore = defineStore('book', {
  state: (): BookState => ({
    books: [],
    loading: false,
    currentBookId: null,
    chapters: null,
    view: null,
    viewChapterIndex: -1,
    characters: [],
    mappingPending: [],
    mappingLoading: false,
    mappingError: null,
  }),

  getters: {
    currentBook(): Book | undefined {
      return this.books.find((b) => b.id === this.currentBookId)
    },
  },

  actions: {
    async loadBooks(force = false): Promise<void> {
      if (!force && this.books.length > 0) return
      this.loading = true
      try {
        this.books = await apiGet<Book[]>('/books')
      } finally {
        this.loading = false
      }
    },

    async importBook(file: File): Promise<Book> {
      const form = new FormData()
      form.append('file', file)
      const book = await apiUpload<Book>('/books/import', form)
      await this.loadBooks(true)
      return book
    },

    async removeBook(bookId: string): Promise<void> {
      await apiDelete(`/books/${bookId}`)
      if (this.currentBookId === bookId) this.resetCurrent()
      this.books = this.books.filter((b) => b.id !== bookId)
    },

    resetCurrent(): void {
      this.currentBookId = null
      this.chapters = null
      this.view = null
      this.characters = []
      this.viewChapterIndex = -1
      this.mappingPending = []
      this.mappingError = null
    },

    async openBook(bookId: string): Promise<void> {
      this.currentBookId = bookId
      this.chapters = await apiGet<ChapterListResponse>(
        `/books/${bookId}/chapters`,
      )
      await this.selectChapter(this.chapters.chapterIndex, true)
      await this.loadCharacters(bookId)
    },

    async selectChapter(
      chapterIndex: number,
      reloadEvenIfSame = false,
    ): Promise<ChapterView> {
      if (!this.currentBookId) throw new Error('未打开书籍')
      if (!reloadEvenIfSame && this.viewChapterIndex === chapterIndex && this.view) {
        return this.view
      }
      this.viewChapterIndex = chapterIndex
      this.view = await apiGet<ChapterView>(
        `/books/${this.currentBookId}/chapters/${chapterIndex}`,
      )
      return this.view
    },

    async loadCharacters(bookId?: string): Promise<Character[]> {
      const target = bookId ?? this.currentBookId
      if (!target) return []
      this.characters = await apiGet<Character[]>(`/books/${target}/characters`)
      return this.characters
    },

    /** 迁移待确认记录（P4-06）：不隐藏、可定位。 */
    async loadMappingPending(revisionId?: string | null): Promise<MappingPendingItem[]> {
      const target = this.currentBookId
      if (!target) return []
      this.mappingLoading = true
      this.mappingError = null
      try {
        const query = revisionId ? `?revisionId=${encodeURIComponent(revisionId)}` : ''
        this.mappingPending = await apiGet<MappingPendingItem[]>(
          `/books/${target}/mapping-pending${query}`,
        )
      } catch (error) {
        this.mappingError = error instanceof Error ? error.message : String(error)
        this.mappingPending = []
      } finally {
        this.mappingLoading = false
      }
      return this.mappingPending
    },

    /** 改名：后端保证角色 ID 与音色不变。 */
    async renameCharacter(characterId: number, name: string): Promise<Character> {
      if (!this.currentBookId) throw new Error('未打开书籍')
      const updated = await apiPut<Character>(
        `/books/${this.currentBookId}/characters/${characterId}/name`,
        { name },
      )
      this.characters = this.characters.map((row) =>
        row.id === updated.id ? updated : row,
      )
      return updated
    },

    /** 自动配音：只填尚未配音的角色（不覆盖人工选择）。 */
    async autoAssignCharacters(): Promise<AutoAssignResult> {
      if (!this.currentBookId) throw new Error('未打开书籍')
      const result = await apiPost<AutoAssignResult>(
        `/books/${this.currentBookId}/characters/auto-assign`,
      )
      await this.loadCharacters()
      return result
    },

    async updateCharacterVoice(
      characterId: number,
      driver: string,
      voiceId: string,
      voiceParams: Record<string, unknown> | null = null,
    ): Promise<void> {
      if (!this.currentBookId) return
      await apiPut(
        `/books/${this.currentBookId}/characters/${characterId}/voice`,
        { driver, voiceId, voiceParams },
      )
      await this.loadCharacters()
    },

    async assignSegmentSpeaker(
      segmentId: string,
      mode: 'character' | 'new' | 'clear',
      characterId?: number,
      name?: string,
    ): Promise<void> {
      if (!this.currentBookId) return
      await apiPost(`/books/${this.currentBookId}/segments/${segmentId}/speaker`, {
        mode,
        characterId,
        name,
      })
      await this.loadCharacters()
      if (this.view) {
        await this.selectChapter(this.viewChapterIndex, true)
      }
    },

    /** 持久化阅读/播放位置（镜像 GUI 切章/离开时 update_position）。 */
    async savePosition(chapterIndex: number, chunkIndex: number): Promise<void> {
      if (!this.currentBookId) return
      await apiPut(`/books/${this.currentBookId}/position`, {
        chapterIndex,
        chunkIndex,
      })
    },
  },
})
