// buildRuns 黄金对拍：与 Python 端产出（tests/fixtures/golden/chapter_views.json）
// 共用同一数据。断言：run 拼接 == 段落原文；kind 与分段逐字符一致；
// 播放区间 [s,e) 切分后 active 覆盖正确。
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { ChapterView } from '../api/types'
import { buildRuns, dialogueSpanIndexOf, speakerAt } from './model'

function loadGolden(): Record<string, ChapterView> {
  const url = new URL('../../../tests/fixtures/golden/chapter_views.json', import.meta.url)
  return JSON.parse(readFileSync(url, 'utf-8')) as Record<string, ChapterView>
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
        expect(runs[runs.length - 1].end).toBe(para.text.length)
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
