// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { StudioLine, StudioRole } from '../../api/types'
import StudioLineList from './StudioLineList.vue'

const roles: StudioRole[] = [
  {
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
  },
  {
    id: 'r-li',
    projectId: 'p1',
    name: '李明',
    alias: '',
    color: '#5b8def',
    voiceMode: 'preset',
    driverId: 'mimo',
    voiceId: '苏打',
    voiceDescription: '',
    locked: false,
    createdAt: '',
    updatedAt: '',
  },
]

function line(overrides: Partial<StudioLine> = {}): StudioLine {
  return {
    id: 'l1',
    projectId: 'p1',
    idx: 0,
    kind: 'narration',
    text: '第一句。',
    roleId: 'r-narrator',
    params: {},
    locked: false,
    status: 'pending',
    audioKey: '',
    durationMs: 0,
    error: '',
    updatedAt: '',
    audioUrl: null,
    ...overrides,
  }
}

function mounts(lines: StudioLine[], extra: Record<string, unknown> = {}): ReturnType<typeof mount> {
  return mount(StudioLineList, {
    props: {
      lines,
      roles,
      narratorRoleId: 'r-narrator',
      selectedId: 'l1',
      busyLineId: null,
      ...extra,
    },
  })
}

describe('StudioLineList', () => {
  it('renders lines, roles and status labels', () => {
    const wrapper = mounts([
      line(),
      line({
        id: 'l2',
        idx: 1,
        kind: 'dialogue',
        text: '第二句。',
        roleId: 'r-li',
        status: 'stale',
        audioKey: 'a'.repeat(32),
        audioUrl: '/api/studio/lines/l2/audio',
        durationMs: 1200,
      }),
    ])
    const rows = wrapper.findAll('.line-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].classes()).toContain('selected')
    expect(rows[0].text()).toContain('待生成')
    expect(rows[1].text()).toContain('需重新生成')
    expect(rows[1].text()).toContain('1.2s')
    expect((rows[1].get('.role-select').element as HTMLSelectElement).value).toBe('r-li')
    expect(rows[1].get('.dot').attributes('style')).toContain('background')
    expect(rows[0].findAll('option')).toHaveLength(3)
  })

  it('emits select when a row is clicked and role when the select changes', async () => {
    const wrapper = mounts([line(), line({ id: 'l2', idx: 1 })])
    await wrapper.findAll('.line-row')[1].trigger('click')
    expect(wrapper.emitted('select')).toEqual([['l2']])
    await wrapper.get('.line-row .role-select').setValue('r-li')
    expect(wrapper.emitted('role')).toEqual([['l1', 'r-li']])
    expect(wrapper.emitted('select')).toHaveLength(1)
  })

  it('emits render with force only for already generated lines', async () => {
    const wrapper = mounts([
      line(),
      line({
        id: 'l2',
        idx: 1,
        status: 'ok',
        audioKey: 'b'.repeat(32),
        audioUrl: '/api/studio/lines/l2/audio',
      }),
    ])
    const buttons = wrapper.findAll('.line-row .render')
    expect(buttons[0].text()).toBe('生成')
    expect(buttons[1].text()).toBe('重生成')
    await buttons[0].trigger('click')
    await buttons[1].trigger('click')
    expect(wrapper.emitted('render')).toEqual([
      ['l1', false],
      ['l2', true],
    ])
  })

  it('labels stale/failed lines and disables play without audio', async () => {
    const wrapper = mounts([
      line({ status: 'stale', audioUrl: '/api/studio/lines/l1/audio', audioKey: 'c'.repeat(32) }),
      line({ id: 'l2', idx: 1, status: 'failed', error: '上游失败' }),
    ])
    const buttons = wrapper.findAll('.line-row .render')
    expect(buttons[0].text()).toBe('更新')
    expect(buttons[1].text()).toBe('重试')
    expect(wrapper.findAll('.line-row .play')[1].attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('上游失败')
  })

  it('emits play/lock and shows busy state', async () => {
    const wrapper = mounts(
      [
        line({
          status: 'ok',
          audioKey: 'd'.repeat(32),
          audioUrl: '/api/studio/lines/l1/audio',
        }),
      ],
      { busyLineId: 'l1' },
    )
    const row = wrapper.get('.line-row')
    expect(row.get('.render').text()).toBe('生成中…')
    expect(row.get('.render').attributes('disabled')).toBeDefined()
    expect(row.get('.play').attributes('disabled')).toBeDefined()
    await row.get('.lock').trigger('click')
    expect(wrapper.emitted('lock')).toEqual([['l1']])
  })

  it('shows lock mark and emits play when audio exists', async () => {
    const wrapper = mounts([
      line({
        locked: true,
        status: 'ok',
        audioKey: 'e'.repeat(32),
        audioUrl: '/api/studio/lines/l1/audio',
      }),
    ])
    expect(wrapper.text()).toContain('🔒')
    await wrapper.get('.line-row .play').trigger('click')
    expect(wrapper.emitted('play')).toEqual([['l1']])
    expect(wrapper.get('.line-row .lock').text()).toBe('🔒')
  })
})
