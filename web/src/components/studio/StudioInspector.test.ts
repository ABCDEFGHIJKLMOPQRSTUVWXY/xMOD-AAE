// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type {
  StudioEmotionTagGroup,
  StudioLine,
  StudioLineParams,
  StudioRole,
  StudioTake,
} from '../../api/types'
import StudioInspector from './StudioInspector.vue'

const emotionGroups: StudioEmotionTagGroup[] = [
  { label: '基础情绪', tags: ['开心', '悲伤'] },
  { label: '语调气质', tags: ['温柔'] },
]

function role(overrides: Partial<StudioRole> = {}): StudioRole {
  return {
    id: 'r-narrator',
    projectId: 'p1',
    name: '旁白',
    alias: '',
    color: '#64748b',
    voiceMode: 'preset',
    driverId: 'mimo',
    voiceId: '冰糖',
    voiceDescription: '',
    locked: false,
    createdAt: '',
    updatedAt: '',
    ...overrides,
  }
}

function line(overrides: Partial<StudioLine> = {}): StudioLine {
  return {
    id: 'l1',
    projectId: 'p1',
    idx: 0,
    kind: 'narration',
    text: '你好吗？',
    roleId: 'r-narrator',
    params: {
      emotion: { tags: [], intensity: 1, text: '' },
      pitchSt: 0,
      rate: 1,
      rateMode: 'atempo',
      volumeDb: 0,
      pauseBeforeMs: 0,
      pauseAfterMs: 0,
      inlineTags: [],
    },
    locked: false,
    status: 'ok',
    audioKey: 'a'.repeat(32),
    durationMs: 200,
    error: '',
    updatedAt: '',
    audioUrl: '/api/studio/lines/l1/audio',
    ...overrides,
  }
}

function take(overrides: Partial<StudioTake> = {}): StudioTake {
  return {
    id: 't1',
    lineId: 'l1',
    cacheKey: 'a'.repeat(32),
    params: { pitchSt: 2, emotion: { tags: ['悲伤'] } },
    selected: true,
    createdAt: '',
    audioUrl: '/api/studio/takes/t1/audio',
    ...overrides,
  }
}

function mounts(overrides: {
  line?: Partial<StudioLine>
  roles?: StudioRole[]
  takes?: StudioTake[]
  busy?: boolean
  saving?: boolean
  saveError?: string | null
} = {}): ReturnType<typeof mount> {
  return mount(StudioInspector, {
    props: {
      line: line(overrides.line),
      roles: overrides.roles ?? [role(), role({ id: 'r-a', name: '李明' })],
      emotionGroups,
      takes: overrides.takes ?? [],
      busy: overrides.busy ?? false,
      saving: overrides.saving ?? false,
      saveError: overrides.saveError ?? null,
    },
  })
}

function lastParams(wrapper: ReturnType<typeof mount>): StudioLineParams {
  const events = wrapper.emitted('params') as Array<[string, StudioLineParams]> | undefined
  expect(events && events.length).toBeTruthy()
  return (events as Array<[string, StudioLineParams]>)[events!.length - 1][1]
}

describe('StudioInspector', () => {
  it('toggles emotion tags and caps at three', async () => {
    const wrapper = mounts()
    const chips = wrapper.findAll('.tag-chip')
    const grief = chips.find((chip) => chip.text() === '悲伤')!
    await grief.trigger('click')
    expect(lastParams(wrapper).emotion?.tags).toEqual(['悲伤'])
    expect(grief.classes()).toContain('active')
    await grief.trigger('click')
    expect(lastParams(wrapper).emotion?.tags).toEqual([])
  })

  it('emits role change with the selected role id', async () => {
    const wrapper = mounts()
    await wrapper.get('#line-role').setValue('r-a')
    expect(wrapper.emitted('role')).toEqual([['l1', 'r-a']])
  })

  it('clamps pitch/rate/volume/pause inputs before emitting', async () => {
    const wrapper = mounts()
    await wrapper.get('#pitch-st').setValue('2')
    expect(lastParams(wrapper).pitchSt).toBe(2)
    await wrapper.get('#pitch-st').setValue('99')
    expect(lastParams(wrapper).pitchSt).toBe(2)
    await wrapper.get('#pitch-st').setValue('-99')
    expect(lastParams(wrapper).pitchSt).toBe(-2)

    await wrapper.get('#rate').setValue('1.5')
    expect(lastParams(wrapper).rate).toBe(1.5)
    await wrapper.get('#rate').setValue('9')
    expect(lastParams(wrapper).rate).toBe(2)

    await wrapper.get('#volume-db').setValue('-3.5')
    expect(lastParams(wrapper).volumeDb).toBe(-3.5)
    await wrapper.get('#volume-db').setValue('50')
    expect(lastParams(wrapper).volumeDb).toBe(6)

    await wrapper.get('#pause-before').setValue('500')
    expect(lastParams(wrapper).pauseBeforeMs).toBe(500)
    await wrapper.get('#pause-before').setValue('99999')
    expect(lastParams(wrapper).pauseBeforeMs).toBe(3000)
    await wrapper.get('#pause-after').setValue('200')
    expect(lastParams(wrapper).pauseAfterMs).toBe(200)
  })

  it('emits intensity and guide edits', async () => {
    const wrapper = mounts()
    await wrapper.get('#emotion-intensity').setValue('1.6')
    expect(lastParams(wrapper).emotion?.intensity).toBe(1.6)
    await wrapper.get('#emotion-guide').setValue('  低声一点  ')
    expect(lastParams(wrapper).emotion?.text).toBe('低声一点')
  })

  it('disables instruction-only controls for voicedesign roles but keeps post-processing controls', async () => {
    const designer = role({
      id: 'r-design',
      name: '设计者',
      voiceMode: 'voicedesign',
      voiceId: '',
      voiceDescription: '清亮女声',
    })
    const wrapper = mounts({
      line: { roleId: 'r-design' },
      roles: [role(), designer],
    })
    expect(wrapper.get('#emotion-intensity').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#emotion-guide').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#rate').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('#pitch-st').attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).toContain('音色设计模式')
    expect(wrapper.text()).toContain('语速在本地后处理生效')
  })

  it('emits rate mode selection and warns when voicedesign falls back to atempo', async () => {
    const wrapper = mounts()
    await wrapper.get('#rate-mode').setValue('instruction')
    expect(lastParams(wrapper).rateMode).toBe('instruction')

    const designer = role({
      id: 'r-design',
      name: '设计者',
      voiceMode: 'voicedesign',
      voiceId: '',
      voiceDescription: '清亮女声',
    })
    const fallback = mounts({
      line: {
        roleId: 'r-design',
        params: {
          emotion: { tags: [], intensity: 1, text: '' },
          pitchSt: 0,
          rate: 0.8,
          rateMode: 'instruction',
          volumeDb: 0,
          pauseBeforeMs: 0,
          pauseAfterMs: 0,
          inlineTags: [],
        },
      },
      roles: [role(), designer],
    })
    expect(fallback.text()).toContain('voicedesign 模式无法发送指令')
    await fallback.get('#rate-mode').setValue('atempo')
    expect(lastParams(fallback).rateMode).toBe('atempo')
  })

  it('adds quick/custom inline tags and removes them', async () => {
    const wrapper = mounts()
    const quick = wrapper.findAll('.quick-tag').find((button) => button.text() === '（叹气）')!
    await quick.trigger('click')
    expect(lastParams(wrapper).inlineTags).toEqual([{ at: 4, tag: '（叹气）' }])

    await wrapper.get('#inline-tag-text').setValue('（轻笑）')
    await wrapper.get('#inline-tag-at').setValue('1')
    await wrapper.get('#add-inline-tag').trigger('click')
    expect(lastParams(wrapper).inlineTags).toEqual([
      { at: 1, tag: '（轻笑）' },
      { at: 4, tag: '（叹气）' },
    ])
    expect((wrapper.get('#inline-tag-text').element as HTMLInputElement).value).toBe('')

    await wrapper.findAll('.inline-tag-item .remove-tag')[0].trigger('click')
    expect(lastParams(wrapper).inlineTags).toEqual([{ at: 4, tag: '（叹气）' }])
  })

  it('edits inline tag position, clamps it and re-sorts by position', async () => {
    const wrapper = mounts({
      line: {
        params: {
          ...line().params,
          inlineTags: [
            { at: 1, tag: '（轻笑）' },
            { at: 4, tag: '（叹气）' },
          ],
        },
      },
    })
    const atInputs = wrapper.findAll('.inline-tag-item .inline-tag-at')
    expect(atInputs).toHaveLength(2)
    await atInputs[0].setValue('99')
    expect(lastParams(wrapper).inlineTags).toEqual([
      { at: 4, tag: '（轻笑）' },
      { at: 4, tag: '（叹气）' },
    ])
    await wrapper.findAll('.inline-tag-item .inline-tag-at')[1].setValue('0')
    expect((lastParams(wrapper).inlineTags ?? []).map((item) => item.at)).toEqual([0, 4])
  })

  it('only enables save-text when the text is dirty and valid, then emits trimmed text', async () => {
    const wrapper = mounts()
    expect(wrapper.get('#save-text').attributes('disabled')).toBeDefined()
    await wrapper.get('#inspector-text').setValue('  新文本。 ')
    expect(wrapper.get('#save-text').attributes('disabled')).toBeUndefined()
    await wrapper.get('#save-text').trigger('click')
    expect(wrapper.emitted('text')).toEqual([['l1', '新文本。']])
    await wrapper.get('#inspector-text').setValue('   ')
    expect(wrapper.get('#save-text').attributes('disabled')).toBeDefined()
  })

  it('emits audition/regenerate/lock actions', async () => {
    const wrapper = mounts()
    await wrapper.get('#audition').trigger('click')
    await wrapper.get('#regenerate').trigger('click')
    await wrapper.get('#toggle-lock').trigger('click')
    expect(wrapper.emitted('audition')).toHaveLength(1)
    expect(wrapper.emitted('regenerate')).toHaveLength(1)
    expect(wrapper.emitted('lock')).toHaveLength(1)
  })

  it('renders take history and forwards take actions', async () => {
    const wrapper = mounts({ takes: [take()] })
    expect(wrapper.text()).toContain('生成历史（1）')
    expect(wrapper.text()).toContain('音高 +2.00st')
    expect(wrapper.text()).toContain('当前')
    expect(wrapper.find('.take-time').exists()).toBe(true)
    await wrapper.get('.take-play').trigger('click')
    expect(wrapper.emitted('play')).toEqual([['/api/studio/takes/t1/audio']])
    expect(wrapper.get('.take-select').attributes('disabled')).toBeDefined()
    await wrapper.get('.take-delete').trigger('click')
    expect(wrapper.emitted('delete-take')).toEqual([['t1']])
  })

  it('shows save error and disables actions while busy', () => {
    const wrapper = mounts({ busy: true, saving: true, saveError: '参数不合法' })
    expect(wrapper.text()).toContain('正在保存参数')
    expect(wrapper.text()).toContain('参数保存失败：参数不合法')
    expect(wrapper.get('#audition').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#regenerate').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#toggle-lock').attributes('disabled')).toBeDefined()
  })
})
