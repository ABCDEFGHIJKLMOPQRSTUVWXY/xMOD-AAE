// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({
  listProjects: vi.fn(),
  createProject: vi.fn(),
  getProject: vi.fn(),
  patchProject: vi.fn(),
  deleteProject: vi.fn(),
  splitProject: vi.fn(),
  createRole: vi.fn(),
  patchRole: vi.fn(),
  deleteRole: vi.fn(),
  patchLine: vi.fn(),
  renderLine: vi.fn(),
  listTakes: vi.fn(),
  selectTake: vi.fn(),
  deleteTake: vi.fn(),
  renderProject: vi.fn(),
  getJob: vi.fn(),
  cancelJob: vi.fn(),
  exportProject: vi.fn(),
  labelProject: vi.fn(),
  designRoleSamples: vi.fn(),
  uploadRoleSample: vi.fn(),
  selectRoleSample: vi.fn(),
  clearCache: vi.fn(),
  emotionTags: vi.fn(),
}))

vi.mock('../api/studio', () => ({ studioApi: api }))

import type {
  StudioLine,
  StudioProjectDetail,
  StudioProjectSummary,
  StudioRole,
} from '../api/types'
import StudioPage from './StudioPage.vue'

class FakeAudio {
  src: string
  play = vi.fn(async () => undefined)
  pause = vi.fn()
  constructor(src: string) {
    this.src = src
  }
}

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
    text: '第一句。',
    roleId: 'r-narrator',
    params: {
      emotion: { tags: [], intensity: 1, text: '' },
      pitchSt: 0,
      rate: 1,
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

function detail(overrides: Partial<StudioProjectDetail> = {}): StudioProjectDetail {
  return {
    id: 'p1',
    title: '项目一',
    createdAt: '',
    updatedAt: '',
    narratorRoleId: 'r-narrator',
    roles: [role()],
    lines: [line()],
    ...overrides,
  }
}

const summary: StudioProjectSummary = {
  id: 'p1',
  title: '项目一',
  lineCount: 2,
  createdAt: '',
  updatedAt: '',
}

function mountPage(): ReturnType<typeof mount> {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(StudioPage, { global: { plugins: [pinia] } })
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset())
  api.listProjects.mockResolvedValue({ projects: [summary] })
  api.emotionTags.mockResolvedValue({
    groups: [{ label: '基础情绪', tags: ['开心', '悲伤'] }],
  })
  api.listTakes.mockResolvedValue({ takes: [] })
  vi.stubGlobal('Audio', FakeAudio)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('StudioPage 首页', () => {
  it('lists projects and creates a project from pasted text', async () => {
    api.createProject.mockResolvedValueOnce(
      detail({ title: '我的项目', lines: [line({ id: 'l9', text: '新项目第一句。' })] }),
    )
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('配音工作台')
    expect(wrapper.text()).toContain('项目一')

    await wrapper.get('#project-title').setValue('我的项目')
    await wrapper.get('#project-text').setValue('  新项目第一句。  ')
    await wrapper.get('#create-project').trigger('click')
    await flushPromises()
    expect(api.createProject).toHaveBeenCalledWith({
      title: '我的项目',
      text: '新项目第一句。',
    })
    expect(wrapper.text()).toContain('新项目第一句。')
    expect(wrapper.find('#audition').exists()).toBe(true)
  })

  it('disables create when text is empty and opens/deletes projects', async () => {
    api.getProject.mockResolvedValueOnce(detail({ lines: [line()] }))
    api.deleteProject.mockResolvedValueOnce({ ok: true })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.get('#create-project').attributes('disabled')).toBeDefined()

    const openButton = wrapper.get('.project-open')
    await openButton.trigger('click')
    await flushPromises()
    expect(api.getProject).toHaveBeenCalledWith('p1')
    expect(wrapper.text()).toContain('第一句。')

    await wrapper.get('#back-to-projects').trigger('click')
    await flushPromises()
    await wrapper.get('.project-delete').trigger('click')
    await flushPromises()
    expect(api.deleteProject).toHaveBeenCalledWith('p1')
  })
})

describe('StudioPage 编辑器', () => {
  async function openEditor(project: StudioProjectDetail = detail({
    lines: [
      line(),
      line({
        id: 'l2',
        idx: 1,
        kind: 'dialogue',
        text: '第二句。',
        roleId: null,
        status: 'pending',
        audioKey: '',
        durationMs: 0,
        audioUrl: null,
      }),
    ],
  })): Promise<ReturnType<typeof mount>> {
    api.getProject.mockResolvedValueOnce(project)
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('.project-open').trigger('click')
    await flushPromises()
    return wrapper
  }

  it('opens the editor, selects lines and flushes params before auditioning', async () => {
    const wrapper = await openEditor()
    expect(wrapper.text()).toContain('项目一')
    expect(wrapper.findAll('.line-row')).toHaveLength(2)
    expect(wrapper.find('#pitch-st').exists()).toBe(true)

    await wrapper.get('#pitch-st').setValue('2')
    api.patchLine.mockResolvedValueOnce(
      line({ params: { ...line().params, pitchSt: 2 }, status: 'stale' }),
    )
    const rendered = line({ params: { ...line().params, pitchSt: 2 } })
    api.renderLine.mockResolvedValueOnce(rendered)
    await wrapper.get('#audition').trigger('click')
    await flushPromises()
    expect(api.patchLine).toHaveBeenCalledWith('l1', {
      params: expect.objectContaining({ pitchSt: 2 }),
    })
    expect(api.renderLine).toHaveBeenCalledWith('l1', { force: false })
    expect(api.listTakes).toHaveBeenCalled()

    api.renderLine.mockResolvedValueOnce(rendered)
    await wrapper.get('#regenerate').trigger('click')
    await flushPromises()
    expect(api.renderLine).toHaveBeenLastCalledWith('l1', { force: true })

    // 选中第二句 → 加载它的生成历史
    await wrapper.findAll('.line-row')[1].trigger('click')
    await flushPromises()
    expect(api.listTakes).toHaveBeenLastCalledWith('l2')
  })

  it('saves text, role and lock through the store actions', async () => {
    const wrapper = await openEditor()
    api.patchLine.mockResolvedValueOnce(line({ text: '改过的第一句。', status: 'stale' }))
    await wrapper.get('#inspector-text').setValue('改过的第一句。')
    await wrapper.get('#save-text').trigger('click')
    await flushPromises()
    expect(api.patchLine).toHaveBeenCalledWith('l1', { text: '改过的第一句。' })

    api.patchLine.mockResolvedValueOnce(line({ locked: true }))
    await wrapper.get('#toggle-lock').trigger('click')
    await flushPromises()
    expect(api.patchLine).toHaveBeenLastCalledWith('l1', { locked: true })

    api.patchLine.mockResolvedValueOnce(line({ roleId: null }))
    await wrapper.get('.line-row .role-select').setValue('')
    await flushPromises()
    expect(api.patchLine).toHaveBeenLastCalledWith('l1', { roleId: null })
  })

  it('renders pending lines, exports and shows the download link', async () => {
    const wrapper = await openEditor()
    const renderButton = wrapper.get('#render-project')
    expect(renderButton.text()).toContain('(1)')
    api.renderProject.mockResolvedValueOnce({ jobId: 'j1', total: 1 })
    api.getJob.mockResolvedValueOnce({
      jobId: 'j1',
      projectId: 'p1',
      status: 'done',
      total: 1,
      done: 1,
      failed: 0,
      currentLineId: '',
      errors: [],
      createdAt: '',
    })
    api.getProject.mockResolvedValueOnce(detail({ lines: [line(), line({ id: 'l2', idx: 1 })] }))
    await renderButton.trigger('click')
    await flushPromises()
    expect(api.renderProject).toHaveBeenCalledWith('p1', { staleOnly: true, force: false })
    expect(api.getJob).toHaveBeenCalledWith('j1')

    api.exportProject.mockResolvedValueOnce({
      exportId: 'e1',
      projectId: 'p1',
      format: 'mp3',
      fileName: 'e1.mp3',
      downloadUrl: '/api/studio/exports/e1/download',
      srtUrl: '/api/studio/exports/e1/srt',
      durationMs: 4500,
      lineCount: 2,
      createdAt: '',
      timeline: { projectId: 'p1', durationMs: 4500, lines: [] },
    })
    api.getProject.mockResolvedValueOnce(detail())
    await wrapper.get('#export-format').setValue('wav')
    await wrapper.get('#export-project').trigger('click')
    await flushPromises()
    expect(api.exportProject).toHaveBeenCalledWith('p1', {
      format: 'wav',
      autoRender: true,
    })
    const link = wrapper.get('#export-download')
    expect(link.attributes('href')).toContain('/api/studio/exports/e1/download')
    expect(wrapper.get('#export-srt').attributes('href')).toContain(
      '/api/studio/exports/e1/srt',
    )
    const timeline = wrapper.get('#export-timeline')
    expect(timeline.attributes('href')).toContain('data:application/json')
    expect(timeline.attributes('download')).toBe('timeline-e1.json')
  })

  it('exports with autoRender disabled when the checkbox is unchecked', async () => {
    const wrapper = await openEditor()
    api.exportProject.mockResolvedValueOnce({
      exportId: 'e9',
      projectId: 'p1',
      format: 'mp3',
      fileName: 'e9.mp3',
      downloadUrl: '/api/studio/exports/e9/download',
      srtUrl: '/api/studio/exports/e9/srt',
      durationMs: 200,
      lineCount: 1,
      createdAt: '',
      timeline: { projectId: 'p1', durationMs: 200, lines: [] },
    })
    api.getProject.mockResolvedValueOnce(detail())
    await wrapper.get('#export-auto-render').setValue(false)
    await wrapper.get('#export-project').trigger('click')
    await flushPromises()
    expect(api.exportProject).toHaveBeenCalledWith('p1', {
      format: 'mp3',
      autoRender: false,
    })
  })

  it('labels lines with AI and shows a summary message', async () => {
    const wrapper = await openEditor()
    api.labelProject.mockResolvedValueOnce({
      updated: 2,
      createdRoles: [role({ id: 'r-ai', name: 'AI 角色', source: 'llm' })],
      failed: [{ lineId: 'x', reason: '不存在' }],
      skippedLocked: 1,
    })
    api.getProject.mockResolvedValueOnce(
      detail({
        roles: [role(), role({ id: 'r-ai', name: 'AI 角色', source: 'llm' })],
      }),
    )
    await wrapper.get('#label-project').trigger('click')
    await flushPromises()
    expect(api.labelProject).toHaveBeenCalledWith('p1', {})
    const text = wrapper.get('#label-result').text()
    expect(text).toContain('更新 2 句')
    expect(text).toContain('新建角色 1 个（AI 角色）')
    expect(text).toContain('失败 1 条')
    expect(text).toContain('跳过锁定 1 句')
  })

  it('cancels an in-flight batch render', async () => {
    const wrapper = await openEditor()
    const cancelledJob = {
      jobId: 'j2',
      projectId: 'p1',
      status: 'cancelled' as const,
      total: 2,
      done: 0,
      failed: 0,
      currentLineId: '',
      errors: [],
      createdAt: '',
    }
    api.renderProject.mockResolvedValueOnce({ jobId: 'j2', total: 2 })
    let release!: (job: typeof cancelledJob) => void
    api.getJob.mockImplementationOnce(
      () => new Promise((resolve) => {
        release = resolve
      }),
    )
    api.cancelJob.mockResolvedValueOnce(cancelledJob)
    api.getProject.mockResolvedValueOnce(detail())
    await wrapper.get('#render-project').trigger('click')
    await flushPromises()
    expect(wrapper.find('#cancel-render').exists()).toBe(true)
    expect(wrapper.get('#render-project').attributes('disabled')).toBeDefined()
    await wrapper.get('#cancel-render').trigger('click')
    await flushPromises()
    expect(api.cancelJob).toHaveBeenCalledWith('j2')
    release(cancelledJob)
    await flushPromises()
    await flushPromises()
    expect(wrapper.find('#cancel-render').exists()).toBe(false)
  })

  it('clears the studio cache from the project list', async () => {
    api.listProjects.mockResolvedValue({ projects: [summary] })
    api.clearCache.mockResolvedValueOnce({ removedFiles: 4, freedBytes: 4096 })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#clear-cache').trigger('click')
    await flushPromises()
    expect(api.clearCache).toHaveBeenCalledTimes(1)
    expect(wrapper.get('#cache-result').text()).toContain('已清理 4 个缓存文件')
    expect(wrapper.get('#cache-result').text()).toContain('4.0 KB')
  })

  it('drives role sample generation and selection from the editor', async () => {
    const designer = role({
      id: 'r-design',
      name: '设计者',
      voiceMode: 'voicedesign',
      voiceId: '',
      voiceDescription: '清亮女声',
    })
    const cloned = role({
      ...designer,
      voiceMode: 'voiceclone',
      voiceId: 'r-design',
    })
    api.getProject.mockResolvedValueOnce(
      detail({
        roles: [role(), designer],
        lines: [
          line(),
          line({ id: 'l2', idx: 1, kind: 'dialogue', roleId: 'r-design' }),
        ],
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('.project-open').trigger('click')
    await flushPromises()
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    await wrapper.get('#sample-text').setValue('试音。')
    api.designRoleSamples.mockResolvedValueOnce({
      roleId: 'r-design',
      samples: [
        {
          sampleId: 's1',
          audioUrl: '/api/studio/samples/s1/audio',
          durationMs: 4200,
        },
      ],
    })
    await wrapper.get('#design-samples').trigger('click')
    await flushPromises()
    expect(api.designRoleSamples).toHaveBeenCalledWith('r-design', {
      count: 3,
      text: '试音。',
    })
    expect(wrapper.get('.role-sample').text()).toContain('4.2s')
    await wrapper.get('.sample-play').trigger('click')
    expect(wrapper.find('.role-sample').exists()).toBe(true)
    api.selectRoleSample.mockResolvedValueOnce(cloned)
    api.getProject.mockResolvedValueOnce(detail({ roles: [role(), cloned] }))
    await wrapper.get('.sample-use').trigger('click')
    await flushPromises()
    expect(api.selectRoleSample).toHaveBeenCalledWith('r-design', { sampleId: 's1' })
    expect(wrapper.find('.role-sample').exists()).toBe(false)
  })

  it('manages roles: create, update and remove', async () => {
    api.getProject.mockResolvedValueOnce(
      detail({
        roles: [role(), role({ id: 'r-li', name: '李明', voiceId: '苏打' })],
      }),
    )
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('.project-open').trigger('click')
    await flushPromises()

    api.createRole.mockResolvedValueOnce(role({ id: 'r-new', name: '王芳' }))
    api.getProject.mockResolvedValueOnce(
      detail({
        roles: [
          role(),
          role({ id: 'r-li', name: '李明', voiceId: '苏打' }),
          role({ id: 'r-new', name: '王芳' }),
        ],
      }),
    )
    await wrapper.get('#role-name').setValue('王芳')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.createRole).toHaveBeenCalledWith('p1', {
      name: '王芳',
      alias: '',
      voiceMode: 'preset',
      voiceId: '冰糖',
      voiceDescription: '',
    })

    api.patchRole.mockResolvedValueOnce(role({ id: 'r-li', name: '李小明' }))
    api.getProject.mockResolvedValueOnce(
      detail({
        roles: [role(), role({ id: 'r-li', name: '李小明', voiceId: '苏打' })],
      }),
    )
    await wrapper.findAll('.role-row')[1].get('.role-edit').trigger('click')
    await wrapper.get('#role-name').setValue('李小明')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.patchRole).toHaveBeenCalledWith('r-li', {
      name: '李小明',
      alias: '',
      voiceMode: 'preset',
      voiceId: '苏打',
      voiceDescription: '',
    })

    api.deleteRole.mockResolvedValueOnce({ ok: true })
    api.getProject.mockResolvedValueOnce(detail())
    await wrapper.findAll('.role-row')[1].get('.role-delete').trigger('click')
    await flushPromises()
    expect(api.deleteRole).toHaveBeenCalledWith('r-li')
  })
})
