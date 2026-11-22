// 书籍/章节/角色 store（书架 ↔ 阅读三栏）。
import { defineStore } from 'pinia'
import { apiDelete, apiGet, apiPost, apiPut, apiUpload } from '../api/client'
import type {
  Book,
  ChapterListResponse,
  ChapterView,
  Character,
} from '../api/types'

interface BookState {
  books: Book[]
  loading: boolean
  currentBookId: string | null
  chapters: ChapterListResponse | null
  view: ChapterView | null
  viewChapterIndex: number
  characters: Character[]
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
