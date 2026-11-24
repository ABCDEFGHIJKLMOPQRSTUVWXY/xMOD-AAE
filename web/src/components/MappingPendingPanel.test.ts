// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { MappingPendingItem } from '../api/types'
import MappingPendingPanel from './MappingPendingPanel.vue'

function item(overrides: Partial<MappingPendingItem> = {}): MappingPendingItem {
  return {
    id: 1,
    kind: 'segment',
    fromRef: 'ch2:p5:s1|9',
    chapterIndex: 2,
    paraIndex: 5,
    spanIndex: 1,
    candidates: ['ch2:p5:s1', 'ch2:p6:s0'],
    reason: 'ambiguous',
    toRevisionId: 'rev-2',
    createdAt: null,
    ...overrides,
  }
}

describe('MappingPendingPanel', () => {
  it('renders location, reason and candidates without hiding records', async () => {
    const wrapper = mount(MappingPendingPanel, {
      props: { items: [item()], loading: false, error: null },
    })
    const text = wrapper.text()
    expect(text).toContain('待确认（1）')
    expect(text).toContain('对白归属')
    expect(text).toContain('多个候选')
    expect(text).toContain('第 3 章 · 段 5 · 第 2 句')
    expect(text).toContain('ch2:p5:s1')

    const buttons = wrapper.findAll('button')
    await buttons.find((node) => node.text() === '定位')!.trigger('click')
    await buttons.find((node) => node.text() === '指定角色…')!.trigger('click')
    expect(wrapper.emitted('locate')?.[0]?.[0]).toMatchObject({ id: 1 })
    expect(wrapper.emitted('assign')?.[0]?.[0]).toMatchObject({ id: 1 })
  })

  it('only offers locate for progress records and shows the empty state', () => {
    const progress = item({ kind: 'progress', paraIndex: null, spanIndex: null, fromRef: '4,12' })
    const wrapper = mount(MappingPendingPanel, {
      props: { items: [progress], loading: false, error: null },
    })
    expect(wrapper.text()).toContain('阅读进度')
    expect(
      wrapper.findAll('button').some((node) => node.text() === '指定角色…'),
    ).toBe(false)

    const empty = mount(MappingPendingPanel, {
      props: { items: [], loading: false, error: null },
    })
    expect(empty.text()).toContain('没有待确认记录')
  })

  it('shows load errors instead of a silent empty list', () => {
    const wrapper = mount(MappingPendingPanel, {
      props: { items: [], loading: false, error: '网络错误' },
    })
    expect(wrapper.text()).toContain('网络错误')
  })
})
