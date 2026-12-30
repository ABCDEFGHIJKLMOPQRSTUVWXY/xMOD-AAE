// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { StudioRole } from '../../api/types'
import StudioRolesPanel from './StudioRolesPanel.vue'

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

function mounts(roles: StudioRole[] = [role(), role({ id: 'r-li', name: '李明', voiceId: '苏打' })]): ReturnType<typeof mount> {
  return mount(StudioRolesPanel, {
    props: { roles, narratorRoleId: 'r-narrator', busy: false },
  })
}

describe('StudioRolesPanel', () => {
  it('renders roles and disables deleting the narrator', () => {
    const wrapper = mounts()
    const rows = wrapper.findAll('.role-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('旁白')
    expect(rows[0].get('.role-delete').attributes('disabled')).toBeDefined()
    expect(rows[1].get('.role-delete').attributes('disabled')).toBeUndefined()
    expect(rows[1].text()).toContain('预置：苏打')
  })

  it('emits remove for non-narrator roles', async () => {
    const wrapper = mounts()
    await wrapper.findAll('.role-row')[1].get('.role-delete').trigger('click')
    expect(wrapper.emitted('remove')).toEqual([['r-li']])
  })

  it('creates a preset role from the form and resets it', async () => {
    const wrapper = mounts()
    await wrapper.get('#role-name').setValue('王芳')
    await wrapper.get('#role-alias').setValue('阿芳, 芳姐')
    await wrapper.get('#role-voice').setValue('茉莉')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('create')).toEqual([
      [
        {
          name: '王芳',
          alias: '阿芳, 芳姐',
          voiceMode: 'preset',
          voiceId: '茉莉',
          voiceDescription: '',
        },
      ],
    ])
    expect((wrapper.get('#role-name').element as HTMLInputElement).value).toBe('')
  })

  it('creates a voicedesign role with description only', async () => {
    const wrapper = mounts()
    await wrapper.get('#role-name').setValue('神秘人')
    await wrapper.get('#role-mode').setValue('voicedesign')
    expect(wrapper.find('#role-voice').exists()).toBe(false)
    expect(wrapper.get('#save-role').attributes('disabled')).toBeDefined()
    await wrapper.get('#role-desc').setValue('低沉沙哑的中年男声')
    expect(wrapper.get('#save-role').attributes('disabled')).toBeUndefined()
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('create')).toEqual([
      [
        {
          name: '神秘人',
          alias: '',
          voiceMode: 'voicedesign',
          voiceId: '',
          voiceDescription: '低沉沙哑的中年男声',
        },
      ],
    ])
  })

  it('edits an existing role and emits update', async () => {
    const wrapper = mounts()
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    expect((wrapper.get('#role-name').element as HTMLInputElement).value).toBe('李明')
    await wrapper.get('#role-name').setValue('李小明')
    await wrapper.get('#role-voice').setValue('白桦')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('update')).toEqual([
      [
        'r-li',
        {
          name: '李小明',
          alias: '',
          voiceMode: 'preset',
          voiceId: '白桦',
          voiceDescription: '',
        },
      ],
    ])
  })

  it('cancel resets edit state', async () => {
    const wrapper = mounts()
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    expect(wrapper.find('#cancel-role').exists()).toBe(true)
    await wrapper.get('#cancel-role').trigger('click')
    expect(wrapper.find('#cancel-role').exists()).toBe(false)
    expect((wrapper.get('#role-name').element as HTMLInputElement).value).toBe('')
    expect(wrapper.get('#save-role').text()).toBe('添加角色')
  })

  it('shows AI badge and edits clone roles without losing sample mode', async () => {
    const wrapper = mount(StudioRolesPanel, {
      props: {
        roles: [
          role(),
          role({
            id: 'r-ai',
            name: '王芳',
            source: 'llm',
            voiceMode: 'voiceclone',
            voiceId: 'r-ai',
            voiceDescription: '温柔女声',
          }),
        ],
        narratorRoleId: 'r-narrator',
        busy: false,
      },
    })
    expect(wrapper.findAll('.role-row')[1].text()).toContain('AI')
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    expect((wrapper.get('#role-mode').element as HTMLSelectElement).value).toBe('voiceclone')
    expect(wrapper.text()).toContain('克隆音色由已固化样本决定')
    await wrapper.get('#role-name').setValue('王芳芳')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('update')).toEqual([
      [
        'r-ai',
        {
          name: '王芳芳',
          alias: '',
          voiceMode: 'voiceclone',
          voiceId: 'r-ai',
          voiceDescription: '温柔女声',
        },
      ],
    ])
  })

  it('generates, plays, selects and uploads samples while editing', async () => {
    const sample = {
      sampleId: 's1',
      audioUrl: '/api/studio/samples/s1/audio',
      durationMs: 5200,
    }
    const wrapper = mount(StudioRolesPanel, {
      props: {
        roles: [
          role(),
          role({
            id: 'r-design',
            name: '设计者',
            voiceMode: 'voicedesign',
            voiceId: '',
            voiceDescription: '清亮女声',
          }),
          role({ id: 'r-li', name: '李明', voiceId: '苏打' }),
        ],
        narratorRoleId: 'r-narrator',
        busy: false,
        samplesByRole: { 'r-design': [sample] },
        sampleBusyRole: null,
      },
    })
    expect(wrapper.find('.sample-section').exists()).toBe(false)
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    expect(wrapper.find('.sample-section').exists()).toBe(true)
    await wrapper.get('#sample-text').setValue('自定义试听。')
    await wrapper.get('#design-samples').trigger('click')
    expect(wrapper.emitted('design-samples')).toEqual([['r-design', '自定义试听。']])

    expect(wrapper.get('.role-sample').text()).toContain('5.2s')
    await wrapper.get('.sample-play').trigger('click')
    expect(wrapper.emitted('play-sample')).toEqual([[sample.audioUrl]])
    await wrapper.get('.sample-use').trigger('click')
    expect(wrapper.emitted('select-sample')).toEqual([['r-design', 's1']])

    // 没有音色描述时不能生成试听
    await wrapper.get('#cancel-role').trigger('click')
    await wrapper.findAll('.role-row')[2].get('.role-edit').trigger('click')
    expect(wrapper.get('#design-samples').attributes('disabled')).toBeDefined()

    // 上传文件：转 data URI 并通知父级
    const input = wrapper.get('#sample-file')
    const file = new File(['RIFFxxxxWAVE'], 'sample.wav', { type: 'audio/wav' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await new Promise((resolve) => setTimeout(resolve, 20))
    const uploaded = wrapper.emitted('upload-sample') as unknown[][] | undefined
    expect(uploaded).toBeTruthy()
    expect(uploaded![0][0]).toBe('r-li')
    expect(String(uploaded![0][1])).toContain('data:audio/wav;base64,')
    expect(uploaded![0][2]).toBe('sample.wav')
  })
})
