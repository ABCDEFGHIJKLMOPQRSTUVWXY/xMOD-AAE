// 片段定位与来源标签（P4-05）：按 segment_id 精确定位，不做正文模糊搜索。
//
// segment_id 格式（契约 §1）：ch{chapterIndex}:p{paraIndex}:s{spanIndex}，
// 段内第 spanIndex 个对白（0 起；旁白 s-1 不入对白序号）。该 ID 只在**同一
// revision 内**稳定：换修订后旧 ID 不得用于新正文，由调用方比对 revisionId。
import type { ChapterView, Paragraph, ViewChunk } from '../api/types'

export interface SegmentLocator {
  chapterIndex: number
  paraIndex: number
  spanIndex: number
}

export interface ParagraphRange {
  paraIndex: number
  start: number
  end: number
}

const SEGMENT_ID = /^ch(\d+):p(\d+):s(-?\d+)$/

/** 解析片段 ID；非法（拼错/负数段号）返回 null。 */
export function parseSegmentId(raw: string): SegmentLocator | null {
  const match = SEGMENT_ID.exec((raw || '').trim())
  if (!match) return null
  const chapterIndex = Number(match[1])
  const paraIndex = Number(match[2])
  const spanIndex = Number(match[3])
  if (
    !Number.isSafeInteger(chapterIndex) ||
    !Number.isSafeInteger(paraIndex) ||
    !Number.isSafeInteger(spanIndex) ||
    chapterIndex < 0 ||
    paraIndex < 0 ||
    spanIndex < -1
  ) {
    return null
  }
  return { chapterIndex, paraIndex, spanIndex }
}

export function formatSegmentId(locator: SegmentLocator): string {
  return `ch${locator.chapterIndex}:p${locator.paraIndex}:s${locator.spanIndex}`
}

/** 段落内第 spanIndex 个对白的码点区间；越界返回 null（不猜）。 */
export function dialogueRange(paragraph: Paragraph, spanIndex: number): { start: number; end: number } | null {
  if (spanIndex < 0) return null
  let counter = 0
  for (const segment of paragraph.segments) {
    if (segment.kind !== 'dialogue') continue
    if (counter === spanIndex) return { start: segment.start, end: segment.end }
    counter += 1
  }
  return null
}

/** 在当前章节视图里定位片段；章节不匹配或片段不存在返回 null。 */
export function locateInView(view: ChapterView, locator: SegmentLocator): ParagraphRange | null {
  if (view.chapterIndex !== locator.chapterIndex) return null
  const paragraph = view.paragraphs.find((item) => item.paraIndex === locator.paraIndex)
  if (!paragraph) return null
  if (locator.spanIndex < 0) {
    return { paraIndex: paragraph.paraIndex, start: 0, end: Math.max(0, paragraph.text.length) }
  }
  const range = dialogueRange(paragraph, locator.spanIndex)
  if (!range) return null
  return { paraIndex: paragraph.paraIndex, start: range.start, end: range.end }
}

/** 片段所在的播放 chunk（用于定位后同步播放位置）；找不到返回 null。 */
export function chunkForSegment(view: ChapterView, locator: SegmentLocator): ViewChunk | null {
  const range = locateInView(view, locator)
  if (!range) return null
  const middle = Math.floor((range.start + range.end) / 2)
  return (
    view.chunks.find(
      (chunk) =>
        chunk.paraIndex === range.paraIndex &&
        chunk.start <= middle &&
        middle < chunk.end,
    ) ?? null
  )
}

/** 来源标签：人工 > AI 推断 > 低置信度/未知（无归属）。 */
export function speakerSourceLabel(source: string | null | undefined): string {
  if (source === 'manual') return '人工指定'
  if (source === 'ai') return 'AI 推断'
  return '低置信度/未知'
}

export function speakerTooltip(
  speaker: string | null,
  source: string | null | undefined,
): string {
  const name = speaker || '未知'
  if (source === 'manual') return `角色：${name}（人工指定）`
  if (source === 'ai') return `角色：${name}（AI 推断）`
  return `角色：${name}（低置信度/未知）`
}
