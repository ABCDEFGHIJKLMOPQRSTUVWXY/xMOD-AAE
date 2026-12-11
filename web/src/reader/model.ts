// 阅读区渲染纯模型：把「章节视图段落」切成可着色的文本 runs。
//
// 坐标契约（P2-01）：
// - 后端一切偏移是 **Python 码点**，本模型对外也只用码点：run.start/end、
//   segment.start/end、播放高亮 active 都在同一坐标系，可以直接和后端
//   chunk/segment 比较。BMP 外字符（emoji、扩展汉字）在内是两个 UTF-16 单元，
//   所以 **禁止** 用 text.length 当码点长度，也禁止直接用 text.slice 取范围。
// - 浏览器 DOM（Selection/Range）只认 UTF-16。要把码点交给 DOM 之前，必须
//   过一次 codePointToUtf16；反向用 utf16ToCodePoint。全前端只有这一处实现，
//   与后端 docs/contracts/fixtures/coordinates.v1.json 同一份样本对拍。
import type { Paragraph } from '../api/types'

export interface TextRun {
  start: number
  end: number
  kind: 'dialogue' | 'narration'
  speaker: string | null
  speakerId: number | null
  /** 归属来源（P4-05）：manual / ai / null（旁白或无归属）。 */
  speakerSource: string | null
  active: boolean
  text: string
}

export interface CharRange {
  start: number
  end: number
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

function isHighSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff
}

function isLowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff
}

/** 每个码点对应的 UTF-16 起点，末尾追加总长度（长度 = 码点数 + 1）。 */
export function codePointOffsets(text: string): number[] {
  const offsets: number[] = [0]
  let index = 0
  while (index < text.length) {
    const pair =
      isHighSurrogate(text.charCodeAt(index)) &&
      index + 1 < text.length &&
      isLowSurrogate(text.charCodeAt(index + 1))
    index += pair ? 2 : 1
    offsets.push(index)
  }
  return offsets
}

export function codePointLength(text: string): number {
  return codePointOffsets(text).length - 1
}

/** 码点下标 → UTF-16 下标。越界抛 RangeError（与后端一致，不静默截断）。 */
export function codePointToUtf16(text: string, codePoint: number): number {
  const offsets = codePointOffsets(text)
  if (!Number.isInteger(codePoint) || codePoint < 0 || codePoint >= offsets.length) {
    throw new RangeError('码点下标越界: ' + codePoint)
  }
  return offsets[codePoint]
}

/** UTF-16 下标 → 码点下标；落在代理对中间时向下取整到该字符（与后端一致）。 */
export function utf16ToCodePoint(text: string, utf16Index: number): number {
  const offsets = codePointOffsets(text)
  if (!Number.isInteger(utf16Index) || utf16Index < 0 || utf16Index > offsets[offsets.length - 1]) {
    throw new RangeError('UTF-16 下标越界: ' + utf16Index)
  }
  let low = 0
  let high = offsets.length - 1
  while (low < high) {
    const mid = Math.ceil((low + high) / 2)
    if (offsets[mid] <= utf16Index) low = mid
    else high = mid - 1
  }
  return low
}

/** 按**码点**区间切文本；等价于 Python 的 text[start:end]。 */
export function codePointSlice(text: string, start: number, end: number): string {
  const offsets = codePointOffsets(text)
  if (start < 0 || end > offsets.length - 1 || start > end) {
    throw new RangeError('码点区间越界: [' + start + ', ' + end + ')')
  }
  return text.slice(offsets[start], offsets[end])
}

function ownerSegment(
  paragraph: Paragraph,
  pos: number,
): Paragraph['segments'][number] | null {
  for (const s of paragraph.segments) {
    if (s.start <= pos && pos < s.end) return s
  }
  return null
}

export function buildRuns(
  paragraph: Paragraph,
  active: CharRange | null = null,
  extraBounds: readonly number[] = [],
): TextRun[] {
  const text = paragraph.text
  const offsets = codePointOffsets(text)
  const cpLen = offsets.length - 1
  const bounds = new Set<number>([0, cpLen])
  for (const boundary of extraBounds) bounds.add(clamp(boundary, 0, cpLen))
  for (const s of paragraph.segments) {
    bounds.add(clamp(s.start, 0, cpLen))
    bounds.add(clamp(s.end, 0, cpLen))
  }
  if (active) {
    bounds.add(clamp(active.start, 0, cpLen))
    bounds.add(clamp(active.end, 0, cpLen))
  }
  const points = [...bounds].sort((a, b) => a - b)

  const runs: TextRun[] = []
  for (let i = 0; i + 1 < points.length; i++) {
    const start = points[i]
    const end = points[i + 1]
    if (end <= start) continue
    const mid = (start + end) / 2
    const seg = ownerSegment(paragraph, mid)
    const activeHit =
      active != null && start >= active.start && end <= active.end
    runs.push({
      start,
      end,
      kind: seg?.kind ?? 'narration',
      speaker: seg?.speaker ?? null,
      speakerId: seg?.speakerId ?? null,
      speakerSource: seg?.speakerSource ?? null,
      active: activeHit,
      text: text.slice(offsets[start], offsets[end]),
    })
  }
  return runs
}

/** 某段落在文本里的段内对白序号（与 DB span_index 一致），用于右键/重分析。
 *  offset 是**码点**下标（与后端一致）。 */
export function dialogueSpanIndexOf(paragraph: Paragraph, offset: number): number | null {
  const seg = ownerSegment(paragraph, offset)
  if (!seg || seg.kind !== 'dialogue') return null
  let counter = 0
  for (const s of paragraph.segments) {
    if (s.kind === 'dialogue') {
      if (s.start <= offset && offset < s.end) return counter
      counter++
    }
  }
  return null
}

/** 由段落文本偏移 + 段内码点位置 → 对白序号（0 起），无则 null。 */
export function speakerAt(paragraph: Paragraph, offset: number): string | null {
  const seg = ownerSegment(paragraph, offset)
  return seg && seg.kind === 'dialogue' ? seg.speaker ?? null : null
}
