// ⚠ 自动生成文件，请勿手改。
// 来源：src/server/contracts（pydantic v2）→ scripts/gen_web_contract.py
// 契约版本：1；schema digest：fcdd3a1663272908
// 改动方式：改后端模型 → python scripts/gen_web_contract.py

export const CONTRACT_VERSION = 1 as const
export const CONTRACT_SCHEMA_DIGEST = "fcdd3a1663272908" as const

export interface AckResult {
  ok: boolean
  applied: boolean
  reason: string
  version: number
}

export interface AnalysisDoneEvent {
  jobId: string
  bookId: string
  kind: "full" | "reanalyze"
  count: number
}

export interface AnalysisProgressEvent {
  jobId: string
  bookId: string
  current: number
  total: number
  message: string
}

export interface AnalysisStartResponse {
  state: "idle" | "running" | "done" | "failed" | "cancelled" | "interrupted"
  phase: "queued" | "running" | "cancelling" | "completed" | "partial" | "failed" | "cancelled" | "interrupted"
  jobId: string
  kind: "full" | "reanalyze"
  bookId: string
  segmentIds?: string[] | null
}

export interface AnalysisStatus {
  state: "idle" | "running" | "done" | "failed" | "cancelled" | "interrupted"
  phase?: "queued" | "running" | "cancelling" | "completed" | "partial" | "failed" | "cancelled" | "interrupted" | null
  jobId?: string | null
  kind?: "full" | "reanalyze" | null
  bookId?: string | null
  segmentIds?: string[] | null
  current?: number | null
  total?: number | null
  message?: string | null
  error?: string | null
  resultCount?: number | null
  cancelSeq?: number | null
  cancelling?: boolean | null
  interrupted?: boolean | null
}

export interface AnalysisStatusEvent {
  state: "idle" | "running" | "done" | "failed" | "cancelled" | "interrupted"
  phase?: "queued" | "running" | "cancelling" | "completed" | "partial" | "failed" | "cancelled" | "interrupted" | null
  jobId?: string | null
  kind?: "full" | "reanalyze" | null
  bookId?: string | null
  current?: number | null
  total?: number | null
  message?: string | null
  error?: string | null
  resultCount?: number | null
  cancelling?: boolean | null
}

export interface AssignSpeakerBody {
  mode: "character" | "new" | "clear"
  characterId?: number | null
  name?: string | null
}

export interface AssignedVoice {
  characterId: number
  voiceId: string
}

export interface AudioPendingResponse {
  pending: true
}

export interface AudioPreviewBody {
  text: string
  voiceId: string
  driver?: string
  voiceParams?: Record<string, unknown> | null
}

export interface AudioPreviewResult {
  chunkId: string
  url: string
  format: string
  durationMs: number
  cached: boolean
}

export interface AutoAssignResult {
  assigned: AssignedVoice[]
  skipped: number
}

export interface Book {
  id: string
  title: string
  filepath: string
  chapterIndex: number
  chunkIndex: number
  createdAt: string | null
  revisionId: string | null
  revisionKind: string
  sourceMissing: boolean
  analysisState?: string | null
}

export interface BookScopedEvent {
  bookId: string
}

export interface CacheClearResponse {
  cleared: number
}

export interface CacheInfo {
  dir: string
  files: number
  sizeMb: number
  maxSizeMb: number
}

export interface ChapterListItem {
  index: number
  title: string
}

export interface ChapterListResponse {
  bookId: string
  totalChapters: number
  chapterIndex: number
  revisionId: string | null
  revisionKind: string
  chapters: ChapterListItem[]
}

export interface ChapterView {
  bookId: string
  chapterIndex: number
  title: string
  totalChapters: number
  revisionId: string | null
  revisionKind: string
  paragraphs: Paragraph[]
  chunks: ViewChunk[]
}

export interface ChaptersChangedEvent {
  bookId: string
  chapterIndex?: number | null
}

export interface Character {
  id: number
  book_id: string
  name: string
  gender: string
  age_group: string
  personality: string[]
  role_type: string
  speaking_style: string
  summary: string
  voice_id: string
  profile_json: string
  created_at: string | null
  driver: string | null
  voice_params: Record<string, unknown> | null
  canonical_name: string | null
  first_seen: string | null
  last_seen: string | null
  appearance_count: number
  status: string | null
  pinned: number
  aliases?: string[]
}

export interface ContractInfo {
  version: number
  schemaDigest: string
  groups: string[]
  legacyClientsAllowed: boolean
}

export interface DriverSummary {
  id: string
  voiceCount: number
  defaultNarratorVoice: string
}

export interface DriverVoicesResponse {
  id: string
  defaultNarratorVoice: string
  voices: VoiceInfo[]
}

export interface HealthResponse {
  status: string
  driver: string
  db?: string | null
}

export interface LlmTestBody {
  mode?: string
  endpoint?: string
  model?: string
  apiKey?: string
}

export interface LlmTestResponse {
  ok: boolean
  message: string
}

export interface MappingPendingItem {
  id: number
  kind: string
  fromRef: string
  chapterIndex?: number | null
  paraIndex?: number | null
  spanIndex?: number | null
  candidates?: string[]
  reason: string
  toRevisionId: string
  createdAt?: string | null
}

export interface OkResponse {
  ok: boolean
}

export interface Paragraph {
  paraIndex: number
  text: string
  segments: ParagraphSegment[]
}

export interface ParagraphSegment {
  start: number
  end: number
  kind: "dialogue" | "narration"
  speaker: string | null
  speakerId: number | null
  speakerSource?: string | null
}

export interface PlaybackAckBody {
  index: number
  message?: string
  sessionId?: string | null
  generation?: number | null
  playRequestId?: string | null
  audioChunkId?: string | null
}

export interface PlaybackChunkChangedEvent {
  sessionId: string
  generation: number
  version: number
  index: number
  paraIndex: number
  start: number
  end: number
}

export interface PlaybackErrorEvent {
  sessionId: string
  generation: number
  version: number
  message: string
}

export interface PlaybackEventEnvelope {
  sessionId: string
  generation: number
  version: number
}

export interface PlaybackIndexEvent {
  sessionId: string
  generation: number
  version: number
  index: number
}

export interface PlaybackLoadBody {
  bookId: string
  chapterIndex: number
}

export interface PlaybackPlanInvalidatedEvent {
  reason: string
  keys: string[]
}

export interface PlaybackPlayBody {
  bookId?: string | null
  chapterIndex?: number | null
}

export interface PlaybackPlayEvent {
  sessionId: string
  generation: number
  version: number
  index: number
  url: string
  rate: number
  playRequestId: string
  audioChunkId: string
}

export interface PlaybackProgressEvent {
  sessionId: string
  generation: number
  version: number
  index: number
  total: number
}

export interface PlaybackSeekBody {
  index: number
}

export interface PlaybackSnapshot {
  loaded: boolean
  sessionId: string
  generation: number
  version: number
  activeClientId: string
  pendingPlayRequestId: string | null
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

export interface PlaybackSpeedBody {
  speed: number
}

export interface PlaybackStateEvent {
  sessionId: string
  generation: number
  version: number
  playing: boolean
  paused: boolean
  activeClientId?: string | null
  bookId?: string | null
  chapterIndex?: number | null
  chapterTitle?: string | null
  chunkIndex?: number | null
  totalChunks?: number | null
}

export interface PlaybackVolumeBody {
  volume: number
}

export interface PositionBody {
  chapterIndex: number
  chunkIndex: number
}

export interface ReanalyzeBody {
  bookId: string
  segmentIds?: string[]
}

export interface RejectedSetting {
  key: string
  code: string
  message: string
}

export interface RenameCharacterBody {
  name: string
}

export interface SettingsBody {
  settings: Record<string, string | number | null>
}

export interface SettingsPatchResult {
  applied: string[]
  rejected: RejectedSetting[]
  settings: Record<string, string | boolean>
}

export interface SseEventPayloads {
  play: PlaybackPlayEvent
  buffering: PlaybackIndexEvent
  ready: PlaybackIndexEvent
  pause?: null
  resume?: null
  stop?: null
  playback_finished?: null
  chapter_finished?: null
  chunk_changed: PlaybackChunkChangedEvent
  progress_updated: PlaybackProgressEvent
  state_changed: PlaybackStateEvent
  playback_error: PlaybackErrorEvent
  analysis_progress: AnalysisProgressEvent
  analysis_status: AnalysisStatusEvent
  analysis_done: AnalysisDoneEvent
  characters_updated: BookScopedEvent
  chapters_changed: ChaptersChangedEvent
  settings_changed?: null
  playback_plan_invalidated: PlaybackPlanInvalidatedEvent
}

export interface StartAnalysisBody {
  bookId: string
}

export interface StudioCacheClearResult {
  removedFiles: number
  freedBytes: number
}

export interface StudioDesignSamplesBody {
  count?: number
  text?: string
}

export interface StudioEmotion {
  tags?: string[]
  intensity?: number
  text?: string
}

export interface StudioEmotionTagGroup {
  label: string
  tags: string[]
}

export interface StudioEmotionTagsResponse {
  groups: StudioEmotionTagGroup[]
}

export interface StudioExport {
  exportId: string
  projectId: string
  format: "mp3" | "wav"
  fileName: string
  downloadUrl: string
  srtUrl: string
  durationMs: number
  lineCount: number
  createdAt: string
  timeline: StudioTimeline
}

export interface StudioExportBody {
  format?: "mp3" | "wav"
  autoRender?: boolean
}

export interface StudioInlineTag {
  at: number
  tag: string
}

export interface StudioJob {
  jobId: string
  projectId: string
  status: "queued" | "running" | "done" | "part" | "failed" | "cancelled"
  total: number
  done: number
  failed: number
  currentLineId: string
  errors: StudioJobError[]
  createdAt: string
}

export interface StudioJobAccepted {
  jobId: string
  total: number
}

export interface StudioJobError {
  lineId: string
  error: string
}

export interface StudioLabelBody {
  lineIds?: string[] | null
}

export interface StudioLabelFailure {
  lineId: string
  reason: string
}

export interface StudioLabelResult {
  updated: number
  createdRoles: StudioRole[]
  failed: StudioLabelFailure[]
  skippedLocked?: number
}

export interface StudioLine {
  id: string
  projectId: string
  idx: number
  kind: "narration" | "dialogue"
  text: string
  roleId: string | null
  roleSource?: string
  params: StudioLineParams
  locked: boolean
  status: "pending" | "ok" | "stale" | "failed"
  audioKey: string
  durationMs: number
  error: string
  updatedAt: string
  audioUrl?: string | null
}

export interface StudioLineParams {
  emotion?: StudioEmotion
  pitchSt?: number
  rate?: number
  rateMode?: "atempo" | "instruction"
  volumeDb?: number
  pauseBeforeMs?: number
  pauseAfterMs?: number
  inlineTags?: StudioInlineTag[]
}

export interface StudioLinePatchBody {
  text?: string | null
  roleId?: string | null
  params?: StudioLineParams | null
  locked?: boolean | null
}

export interface StudioLineTakesResponse {
  takes: StudioTake[]
}

export interface StudioProjectCreateBody {
  title?: string
  text: string
}

export interface StudioProjectDetail {
  id: string
  title: string
  createdAt: string
  updatedAt: string
  narratorRoleId: string
  roles: StudioRole[]
  lines: StudioLine[]
}

export interface StudioProjectList {
  projects: StudioProjectSummary[]
}

export interface StudioProjectPatchBody {
  title: string
}

export interface StudioProjectSummary {
  id: string
  title: string
  lineCount: number
  createdAt: string
  updatedAt: string
}

export interface StudioRenderBody {
  force?: boolean
}

export interface StudioRenderProjectBody {
  lineIds?: string[] | null
  staleOnly?: boolean
  force?: boolean
}

export interface StudioRole {
  id: string
  projectId: string
  name: string
  alias: string
  color: string
  voiceMode: "preset" | "voicedesign" | "voiceclone"
  driverId: string
  voiceId: string
  voiceDescription: string
  source?: "user" | "llm"
  locked: boolean
  createdAt: string
  updatedAt: string
}

export interface StudioRoleCreateBody {
  name: string
  alias?: string
  color?: string
  voiceMode?: "preset" | "voicedesign"
  voiceId?: string
  voiceDescription?: string
}

export interface StudioRolePatchBody {
  name?: string | null
  alias?: string | null
  color?: string | null
  voiceMode?: "preset" | "voicedesign" | "voiceclone" | null
  voiceId?: string | null
  voiceDescription?: string | null
}

export interface StudioSample {
  sampleId: string
  audioUrl: string
  durationMs: number
}

export interface StudioSamplesResponse {
  roleId: string
  samples: StudioSample[]
}

export interface StudioSelectSampleBody {
  sampleId: string
}

export interface StudioSplitBody {
  text: string
}

export interface StudioTake {
  id: string
  lineId: string
  cacheKey: string
  params: StudioLineParams
  selected: boolean
  createdAt: string
  audioUrl: string
}

export interface StudioTimeline {
  projectId: string
  durationMs: number
  lines: StudioTimelineLine[]
}

export interface StudioTimelineLine {
  lineId: string
  idx: number
  roleId: string | null
  roleName: string
  kind: string
  text: string
  startMs: number
  endMs: number
}

export interface StudioUploadSampleBody {
  dataBase64: string
  filename?: string
}

export interface TakeoverBody {
  clientId: string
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

export interface VoiceBody {
  driver: string
  voiceId: string
  voiceParams?: Record<string, unknown> | null
}

export interface VoiceDriversResponse {
  current: string
  drivers: DriverSummary[]
}

export interface VoiceInfo {
  name: string
  gender?: string | null
  locale?: string | null
  age_group?: string | null
  description?: string | null
  [key: string]: unknown
}

export type SettingsView = Record<string, string | boolean>

/** SSE 事件名 → data 类型（字段名即 event 名）。 */
export type EventPayloadMap = {
  play: PlaybackPlayEvent
  buffering: PlaybackIndexEvent
  ready: PlaybackIndexEvent
  pause?: null
  resume?: null
  stop?: null
  playback_finished?: null
  chapter_finished?: null
  chunk_changed: PlaybackChunkChangedEvent
  progress_updated: PlaybackProgressEvent
  state_changed: PlaybackStateEvent
  playback_error: PlaybackErrorEvent
  analysis_progress: AnalysisProgressEvent
  analysis_status: AnalysisStatusEvent
  analysis_done: AnalysisDoneEvent
  characters_updated: BookScopedEvent
  chapters_changed: ChaptersChangedEvent
  settings_changed?: null
  playback_plan_invalidated: PlaybackPlanInvalidatedEvent
}

export type EventName = keyof EventPayloadMap
