// buildRuns 黄金对拍：与 Python 端产出（tests/fixtures/golden/chapter_views.json）
// 共用同一数据。断言：run 拼接 == 段落原文；kind 与分段逐字符一致；
// 播放区间 [s,e) 切分后 active 覆盖正确。
//
// P2-01 追加：码点 ↔ UTF-16 共用样本（docs/contracts/fixtures/coordinates.v1.json）
// 与 BMP 外字符的 run 切分——后端偏移是码点，DOM 是 UTF-16。
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { ChapterView, Paragraph } from '../api/types'
import {
  buildRuns,
  codePointLength,
  codePointOffsets,
  codePointSlice,
  codePointToUtf16,
  dialogueSpanIndexOf,
  speakerAt,
  utf16ToCodePoint,
} from './model'

function loadGolden(): Record<string, ChapterView> {
  const url = new URL('../../../tests/fixtures/golden/chapter_views.json', import.meta.url)
  return JSON.parse(readFileSync(url, 'utf-8')) as Record<string, ChapterView>
}

interface CoordinateCase {
  id: string
  text: string
  codePointOffsets: number[]
  utf16Offsets: number[]
}

function loadCoordinateCases(): CoordinateCase[] {
  const url = new URL('../../../docs/contracts/fixtures/coordinates.v1.json', import.meta.url)
  const payload = JSON.parse(readFileSync(url, 'utf-8')) as { cases: CoordinateCase[] }
  return payload.cases
}

describe('buildRuns golden parity', () => {
  const golden = loadGolden()
  const views = [golden.chapter_0, golden.chapter_1, golden.chapter_99]

  for (const view of views) {
    it(`chapter ${view.chapterIndex}: runs tile paragraph text exactly`, () => {
      for (const para of view.paragraphs) {
        const runs = buildRuns(para)
        // 覆盖全段、无空隙
        expect(runs[0].start).toBe(0)
        expect(runs[runs.length - 1].end).toBe(codePointLength(para.text))
        for (let i = 1; i < runs.length; i++) {
          expect(runs[i].start).toBe(runs[i - 1].end)
        }
        expect(runs.map((r) => r.text).join('')).toBe(para.text)

        // kind 与分段逐字符一致
        for (const r of runs) {
          const ch = Math.floor((r.start + r.end) / 2)
          const seg = para.segments.find((s) => s.start <= ch && ch < s.end)
          expect(r.kind).toBe(seg?.kind ?? 'narration')
          expect(r.speaker).toBe(seg?.speaker ?? null)
        }
      }
    })
  }

  it('active range splits runs and marks intersection only', () => {
    const view = golden.chapter_0
    const para = view.paragraphs[2] // 张三远远望见…“是他回来了。”
    const runs = buildRuns(para, { start: 25, end: 31 })
    const actives = runs.filter((r) => r.active)
    expect(actives.length).toBeGreaterThan(0)
    for (const a of actives) {
      expect(a.start).toBeGreaterThanOrEqual(25)
      expect(a.end).toBeLessThanOrEqual(31)
    }
    expect(runs.map((r) => r.text).join('')).toBe(para.text)
    // 对话区间外的 run 不应标 active
    const outside = runs.find((r) => r.end <= 25 || r.start >= 31)
    if (outside) expect(outside.active).toBe(false)
  })

  it('dialogueSpanIndexOf matches segment dialogue order', () => {
    const view = golden.chapter_0
    const para = view.paragraphs[2]
    const idx = dialogueSpanIndexOf(para, 27)
    expect(idx).toBe(0)
    expect(dialogueSpanIndexOf(para, 2)).toBeNull() // 旁白
    expect(speakerAt(para, 27)).toBe('张三')
    expect(speakerAt(para, 5)).toBeNull()
  })
})

describe('code point / UTF-16 共用样本（与 pytest 同一份 fixture）', () => {
  for (const item of loadCoordinateCases()) {
    it(`case ${item.id}: offsets match frozen fixture in both directions`, () => {
      expect(codePointOffsets(item.text)).toEqual(item.utf16Offsets)
      item.codePointOffsets.forEach((codePoint, index) => {
        const utf16 = item.utf16Offsets[index]
        expect(codePointToUtf16(item.text, codePoint)).toBe(utf16)
        expect(utf16ToCodePoint(item.text, utf16)).toBe(codePoint)
      })
    })
  }

  it('rejects out-of-range instead of silently clamping', () => {
    expect(() => codePointToUtf16('ab', 3)).toThrow(RangeError)
    expect(() => utf16ToCodePoint('ab', 3)).toThrow(RangeError)
    expect(() => codePointSlice('ab', 0, 3)).toThrow(RangeError)
  })

  it('floors a UTF-16 offset that lands inside a surrogate pair', () => {
    expect(codePointToUtf16('🎉x', 1)).toBe(2)
    expect(utf16ToCodePoint('🎉x', 1)).toBe(0)
    expect(utf16ToCodePoint('🎉x', 2)).toBe(1)
  })
})

describe('BMP 外字符的 run 切分（P2-01）', () => {
  // 码点：他(0) 说(1) ：(2) “(3) 🎉(4) 好(5) 。(6) ”(7) → 8 个码点、9 个 UTF-16 单元
  const paragraph: Paragraph = {
    paraIndex: 1,
    text: '他说：“🎉好。”',
    segments: [
      { start: 0, end: 3, kind: 'narration', speaker: null, speakerId: null },
      { start: 3, end: 8, kind: 'dialogue', speaker: '张三', speakerId: 7 },
    ],
  }

  it('run offsets stay in code points while text slices by UTF-16', () => {
    const runs = buildRuns(paragraph)
    expect(paragraph.text.length).toBe(9)
    expect(runs[0].start).toBe(0)
    expect(runs[runs.length - 1].end).toBe(8)
    for (let i = 1; i < runs.length; i++) {
      expect(runs[i].start).toBe(runs[i - 1].end)
    }
    expect(runs.map((r) => r.text).join('')).toBe(paragraph.text)
    expect(runs.find((r) => r.kind === 'dialogue')?.text).toBe('“🎉好。”')
  })

  it('playback highlight in code points marks exactly the emoji', () => {
    const runs = buildRuns(paragraph, { start: 4, end: 5 })
    const active = runs.filter((r) => r.active)
    expect(active).toHaveLength(1)
    expect(active[0].text).toBe('🎉')
    expect(runs.map((r) => r.text).join('')).toBe(paragraph.text)
  })

  it('codePointSlice equals python text[start:end]', () => {
    expect(codePointSlice('🎉x', 0, 1)).toBe('🎉')
    expect(codePointSlice('🎉x', 1, 2)).toBe('x')
    expect(dialogueSpanIndexOf(paragraph, 4)).toBe(0)
    expect(speakerAt(paragraph, 4)).toBe('张三')
  })
})

// P4-01 追加：CRLF 与代理对的往返换算（服务端规范文本已把 CRLF 归一为 \n，
// 但 legacy 段落仍可能带原始换行；这里固定「码点=字符数」的换算不因换行漂移）。
describe('CRLF 与代理对往返换算（P4-01）', () => {
  it('counts CRLF as two code points and keeps slices aligned', () => {
    const text = '甲\r\n乙'
    expect(codePointLength(text)).toBe(4)
    expect(codePointToUtf16(text, 3)).toBe(3)
    expect(codePointToUtf16(text, 4)).toBe(4)
    expect(codePointSlice(text, 0, 4)).toBe(text)
    expect(utf16ToCodePoint(text, 3)).toBe(3)
  })

  it('round-trips offsets for surrogates mixed with CRLF', () => {
    const text = '🎉\r\n汉'
    expect(codePointLength(text)).toBe(4)
    const offsets = codePointOffsets(text)
    expect(offsets).toEqual([0, 2, 3, 4, 5])
    for (let cp = 0; cp < offsets.length; cp++) {
      expect(utf16ToCodePoint(text, codePointToUtf16(text, cp))).toBe(cp)
    }
    expect(codePointSlice(text, 1, 3)).toBe('\r\n')
  })
})
