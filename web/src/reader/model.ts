// 阅读区渲染纯模型：把「章节视图段落」切成可着色的文本 runs。
//
// - 段内偏移来自黄金契约（parse_book_text + extract_spans，段内相对）。
// - buildRuns 先收集所有分段边界与（可选）播放高亮区间 [activeStart,
//   activeEnd) 的边界，再按相邻边界产出覆盖全段的 run —— 天然无空隙、
//   不越界，并与分段/播放区间「求交着色」。
import type { Paragraph } from '../api/types'

export interface TextRun {
  start: number
  end: number
  kind: 'dialogue' | 'narration'
  speaker: string | null
  speakerId: number | null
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
): TextRun[] {
  const len = paragraph.text.length
  const bounds = new Set<number>([0, len])
  for (const s of paragraph.segments) {
    bounds.add(clamp(s.start, 0, len))
    bounds.add(clamp(s.end, 0, len))
  }
  if (active) {
    bounds.add(clamp(active.start, 0, len))
    bounds.add(clamp(active.end, 0, len))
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
      active: activeHit,
      text: paragraph.text.slice(start, end),
    })
  }
  return runs
}

/** 某段落在文本里的段内对白序号（与 DB span_index 一致），用于右键/重分析。 */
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

/** 由段落文本偏移 + 段内字符位置 → 对白序号（0 起），无则 null。 */
export function speakerAt(paragraph: Paragraph, offset: number): string | null {
  const seg = ownerSegment(paragraph, offset)
  return seg && seg.kind === 'dialogue' ? seg.speaker : null
}
