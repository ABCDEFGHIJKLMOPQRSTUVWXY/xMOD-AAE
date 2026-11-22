// 与后端 src/server 对齐的类型（黄金契约见 tests/fixtures/golden）。
//
// 章节视图坐标契约：segment/chunk 一律段内相对；dialogue 段 speaker 富化
// 按段内对白序号对齐 DB；chunk 由 reader_service 逐段产出并带音色归属。

export interface Book {
  id: string
  title: string
  filepath: string
  chapterIndex: number
  chunkIndex: number
  createdAt?: string
}

export interface ChapterListItem {
  index: number
  title: string
}

export interface ChapterListResponse {
  bookId: string
  totalChapters: number
  chapterIndex: number
  chapters: ChapterListItem[]
}

export interface ParagraphSegment {
  start: number
  end: number
  kind: 'dialogue' | 'narration'
  speaker: string | null
  speakerId: number | null
}

export interface Paragraph {
  paraIndex: number
  text: string
  segments: ParagraphSegment[]
}

export interface ViewChunk {
  index: number
  paraIndex: number
  start: number
  end: number
  text: string
  driver: string
  voiceId: string
  voiceParams: Record<string, unknown> | null
}

export interface ChapterView {
  bookId: string
  chapterIndex: number
  title: string
  totalChapters: number
  paragraphs: Paragraph[]
  chunks: ViewChunk[]
}

export interface Character {
  id: number
  book_id: string
  name: string
  canonical_name?: string
  gender: string
  age_group: string
  personality: string[]
  role_type: string
  speaking_style: string
  summary: string
  voice_id: string
  driver?: string
  voice_params: Record<string, unknown>
  status?: string
}

export interface PlaybackSnapshot {
  loaded: boolean
  bookId: string | null
  chapterIndex: number
  chapterTitle: string
  chunkIndex: number
  totalChunks: number
  playing: boolean
  paused: boolean
  waiting: number | null
  speed: number
  volume: number
  error: string | null
}

export interface PlaybackEvent {
  index?: number
  paraIndex?: number
  start?: number
  end?: number
  url?: string
  rate?: number
  total?: number
  message?: string
  playing?: boolean
  paused?: boolean
}

export interface DriverSummary {
  id: string
  voiceCount: number
  defaultNarratorVoice: string
}

export interface VoiceInfo {
  name: string
  gender?: string
  locale?: string
  age_group?: string
  description?: string
}

export interface DriverVoicesResponse {
  id: string
  defaultNarratorVoice: string
  voices: VoiceInfo[]
}

export interface CacheInfo {
  dir: string
  files: number
  sizeMb: number
  maxSizeMb: number
}

export interface AnalysisStatus {
  // state 保持旧语义（done 覆盖 completed/partial），完整生命周期看 phase
  state: 'idle' | 'running' | 'done' | 'failed' | 'cancelled' | 'interrupted'
  phase?:
    | 'queued'
    | 'running'
    | 'cancelling'
    | 'completed'
    | 'partial'
    | 'failed'
    | 'cancelled'
    | 'interrupted'
  jobId?: string
  kind?: 'full' | 'reanalyze'
  bookId?: string
  segmentIds?: string[]
  current?: number
  total?: number
  message?: string
  error?: string | null
  resultCount?: number
  cancelSeq?: number
  cancelling?: boolean
  interrupted?: boolean
}
