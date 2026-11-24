import { describe, expect, it } from 'vitest'
import type { ChapterView, Paragraph } from '../api/types'
import {
  chunkForSegment,
  dialogueRange,
  formatSegmentId,
  locateInView,
  parseSegmentId,
  speakerSourceLabel,
  speakerTooltip,
} from './segment'

function paragraph(overrides: Partial<Paragraph> = {}): Paragraph {
  return {
    paraIndex: 2,
    text: '他说：“走吧。”又说：“等等。”',
    segments: [
      { start: 0, end: 3, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      { start: 3, end: 7, kind: 'dialogue', speaker: '张三', speakerId: 1, speakerSource: 'manual' },
      { start: 7, end: 10, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      { start: 10, end: 15, kind: 'dialogue', speaker: '李四', speakerId: 2, speakerSource: 'ai' },
    ],
    ...overrides,
  }
}

function view(overrides: Partial<ChapterView> = {}): ChapterView {
  return {
    bookId: 'b1',
    chapterIndex: 1,
    title: '第一章',
    totalChapters: 3,
    revisionId: 'rev-1',
    revisionKind: 'canonical',
    paragraphs: [paragraph()],
    chunks: [
      { index: 0, paraIndex: 2, start: 0, end: 7, text: '他说：“走吧。”', driver: 'edge-tts', voiceId: 'v1', voiceParams: null },
      { index: 1, paraIndex: 2, start: 7, end: 15, text: '又说：“等等。”', driver: 'edge-tts', voiceId: 'v2', voiceParams: null },
    ],
    ...overrides,
  }
}

describe('parseSegmentId', () => {
  it('parses chapter/paragraph/span', () => {
    expect(parseSegmentId('ch1:p2:s0')).toEqual({ chapterIndex: 1, paraIndex: 2, spanIndex: 0 })
    expect(parseSegmentId(' ch12:p0:s-1 ')).toEqual({ chapterIndex: 12, paraIndex: 0, spanIndex: -1 })
    expect(formatSegmentId({ chapterIndex: 1, paraIndex: 2, spanIndex: 0 })).toBe('ch1:p2:s0')
  })

  it('rejects malformed ids instead of guessing', () => {
    for (const raw of ['', 'ch1:p2', 'c1:p2:s0', 'ch-1:p2:s0', 'ch1:p-2:s0', 'ch1:p2:s-2', 'ch1:p2:sx']) {
      expect(parseSegmentId(raw), raw).toBeNull()
    }
  })
})

describe('dialogueRange / locateInView', () => {
  it('selects the nth dialogue segment, not by text search', () => {
    const para = paragraph()
    expect(dialogueRange(para, 0)).toEqual({ start: 3, end: 7 })
    expect(dialogueRange(para, 1)).toEqual({ start: 10, end: 15 })
    expect(dialogueRange(para, 2)).toBeNull()

    expect(locateInView(view(), { chapterIndex: 1, paraIndex: 2, spanIndex: 1 })).toEqual({
      paraIndex: 2,
      start: 10,
      end: 15,
    })
  })

  it('disambiguates duplicate dialogue text by span index, not by text', () => {
    const duplicate = paragraph({
      paraIndex: 2,
      text: '“好。”他说。“好。”',
      segments: [
        { start: 0, end: 3, kind: 'dialogue', speaker: '甲', speakerId: 1, speakerSource: 'ai' },
        { start: 3, end: 6, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
        { start: 6, end: 9, kind: 'dialogue', speaker: '乙', speakerId: 2, speakerSource: 'ai' },
      ],
    })
    expect(dialogueRange(duplicate, 0)).toEqual({ start: 0, end: 3 })
    expect(dialogueRange(duplicate, 1)).toEqual({ start: 6, end: 9 })
  })

  it('rejects chapter/paragraph mismatches', () => {
    expect(locateInView(view(), { chapterIndex: 2, paraIndex: 2, spanIndex: 0 })).toBeNull()
    expect(locateInView(view(), { chapterIndex: 1, paraIndex: 9, spanIndex: 0 })).toBeNull()
  })

  it('locates a whole paragraph for narration span -1', () => {
    const range = locateInView(view(), { chapterIndex: 1, paraIndex: 2, spanIndex: -1 })
    expect(range?.paraIndex).toBe(2)
    expect(range?.start).toBe(0)
  })
})

describe('chunkForSegment', () => {
  it('maps a segment to the chunk covering its middle', () => {
    const chunk = chunkForSegment(view(), { chapterIndex: 1, paraIndex: 2, spanIndex: 1 })
    expect(chunk?.index).toBe(1)
  })
})

describe('speaker source labels', () => {
  it('distinguishes manual/AI/unknown', () => {
    expect(speakerSourceLabel('manual')).toBe('人工指定')
    expect(speakerSourceLabel('ai')).toBe('AI 推断')
    expect(speakerSourceLabel(null)).toBe('低置信度/未知')
    expect(speakerTooltip('张三', 'manual')).toBe('角色：张三（人工指定）')
    expect(speakerTooltip(null, null)).toBe('角色：未知（低置信度/未知）')
  })
})
