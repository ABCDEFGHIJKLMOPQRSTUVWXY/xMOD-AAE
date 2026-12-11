// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import type { ChapterView, Paragraph } from '../api/types'

const playerStub = vi.hoisted(() => ({
  currentParaIndex: null as number | null,
  currentStart: null as number | null,
  currentEnd: null as number | null,
  playing: false,
  snapshot: { bookId: 'b1', chapterIndex: 0 },
}))

vi.mock('../stores/player', () => ({ usePlayerStore: () => playerStub }))

import ReaderView from './ReaderView.vue'

function paragraph(overrides: Partial<Paragraph> = {}): Paragraph {
  return {
    paraIndex: 1,
    text: '夜色压在屋脊上。',
    segments: [
      { start: 0, end: 9, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
    ],
    ...overrides,
  }
}

function view(overrides: Partial<ChapterView> = {}): ChapterView {
  return {
    bookId: 'b1',
    chapterIndex: 0,
    title: '第一章 归乡',
    totalChapters: 2,
    revisionId: 'rev-1',
    revisionKind: 'canonical',
    paragraphs: [paragraph()],
    chunks: [],
    ...overrides,
  }
}

describe('ReaderView 段落完整性', () => {
  it('keeps paragraph 0 of a canonical chapter (preface/short body)', () => {
    const first = paragraph({
      paraIndex: 0,
      text: '序言：风从北面来。',
      segments: [
        { start: 0, end: 10, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      ],
    })
    const wrapper = mount(ReaderView, {
      props: {
        view: view({
          revisionKind: 'canonical',
          title: '序言',
          paragraphs: [first, paragraph()],
        }),
      },
    })
    expect(wrapper.text()).toContain('序言：风从北面来。')
    expect(wrapper.findAll('p.paragraph')).toHaveLength(2)
  })

  it('does not duplicate the legacy title paragraph, and keeps short paragraphs', () => {
    const titlePara = paragraph({
      paraIndex: 0,
      text: '第一章 归乡',
      segments: [
        { start: 0, end: 6, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      ],
    })
    const short = paragraph({
      paraIndex: 1,
      text: '嗯。',
      segments: [
        { start: 0, end: 3, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      ],
    })
    const wrapper = mount(ReaderView, {
      props: { view: view({ revisionKind: 'legacy', paragraphs: [titlePara, short] }) },
    })
    expect(wrapper.findAll('p.paragraph')).toHaveLength(1)
    expect(wrapper.text()).toContain('嗯。')
    expect(wrapper.findAll('.chapter-title')[0].text()).toBe('第一章 归乡')
  })

  it('seeks title and narration chunks using their code-point bounds', async () => {
    const title = paragraph({ paraIndex: 0, text: '第一章 归乡', segments: [] })
    const body = paragraph({ paraIndex: 1, text: '𠮷星落。松风起。', segments: [] })
    const voice = { driver: 'edge-tts', voiceId: 'v1', voiceParams: null }
    const wrapper = mount(ReaderView, {
      props: {
        view: view({
          paragraphs: [title, body],
          chunks: [
            { ...voice, index: 0, paraIndex: 0, start: 0, end: 6, text: title.text },
            { ...voice, index: 1, paraIndex: 1, start: 0, end: 4, text: '𠮷星落。' },
            { ...voice, index: 2, paraIndex: 1, start: 4, end: 8, text: '松风起。' },
          ],
        }),
      },
    })
    expect(wrapper.findAll('.chapter-title')).toHaveLength(1)
    await wrapper.get('.chapter-title span').trigger('click')
    const parts = wrapper.findAll('.paragraph span')
    expect(parts.map((span) => span.text())).toEqual(['𠮷星落。', '松风起。'])
    await parts[0].trigger('click')
    await parts[1].trigger('click')
    expect(wrapper.emitted('seek-chunk')).toEqual([[0], [1], [2]])
  })
})

describe('ReaderView 来源展示与定位', () => {
  const dialogue = paragraph({
    paraIndex: 2,
    text: '甲说：“走吧。”乙说：“等等。”',
    segments: [
      { start: 0, end: 3, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      { start: 3, end: 8, kind: 'dialogue', speaker: '张三', speakerId: 1, speakerSource: 'manual' },
      { start: 8, end: 11, kind: 'narration', speaker: null, speakerId: null, speakerSource: null },
      { start: 11, end: 16, kind: 'dialogue', speaker: null, speakerId: null, speakerSource: null },
    ],
  })

  it('labels manual, AI and unknown attributions', () => {
    const wrapper = mount(ReaderView, { props: { view: view({ paragraphs: [dialogue] }) } })
    const spans = wrapper.findAll('p.paragraph span')
    const manual = spans.find((node) => node.text() === '“走吧。”')
    const unknown = spans.find((node) => node.text() === '“等等。”')
    expect(manual?.attributes('title')).toBe('角色：张三（人工指定）')
    expect(manual?.classes()).toContain('manual')
    expect(unknown?.attributes('title')).toBe('角色：未知（低置信度/未知）')
    expect(unknown?.classes()).toContain('unknown')
  })

  it('marks located and resume ranges', () => {
    const wrapper = mount(ReaderView, {
      props: {
        view: view({ paragraphs: [dialogue] }),
        located: { paraIndex: 2, start: 11, end: 16 },
        resume: { paraIndex: 2, start: 3, end: 8 },
      },
    })
    const locatedSpan = wrapper.findAll('p.paragraph span').find((node) => node.text() === '“等等。”')
    const resumeSpan = wrapper.findAll('p.paragraph span').find((node) => node.text() === '“走吧。”')
    expect(locatedSpan?.classes()).toContain('located')
    expect(resumeSpan?.classes()).toContain('resume')
  })
})
