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
  StudioLineParams,
  StudioProjectDetail,
  StudioRole,
  StudioTake,
} from '../api/types'
import {
  STUDIO_PATCH_DEBOUNCE_MS,
  resetStudioPendingState,
  useStudioStore,
} from './studio'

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
    createdAt: '2026-01-01 00:00:00',
    updatedAt: '2026-01-01 00:00:00',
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
    updatedAt: '2026-01-01 00:00:00',
    audioUrl: '/api/studio/lines/l1/audio',
    ...overrides,
  }
}

function detail(overrides: Partial<StudioProjectDetail> = {}): StudioProjectDetail {
  return {
    id: 'p1',
    title: '项目一',
    createdAt: '2026-01-01 00:00:00',
    updatedAt: '2026-01-01 00:00:00',
    narratorRoleId: 'r-narrator',
    roles: [role()],
    lines: [line()],
    ...overrides,
  }
}

function take(overrides: Partial<StudioTake> = {}): StudioTake {
  return {
    id: 't1',
    lineId: 'l1',
    cacheKey: 'a'.repeat(32),
    params: {},
    selected: true,
    createdAt: '2026-01-01 00:00:00',
    audioUrl: '/api/studio/takes/t1/audio',
    ...overrides,
  }
}

async function openWith(project: StudioProjectDetail = detail()): Promise<ReturnType<typeof useStudioStore>> {
  api.getProject.mockResolvedValueOnce(project)
  api.listTakes.mockResolvedValueOnce({ takes: [take()] })
  const store = useStudioStore()
  await store.openProject(project.id)
  api.getProject.mockClear()
  api.listTakes.mockClear()
  return store
}

beforeEach(() => {
  resetStudioPendingState()
  setActivePinia(createPinia())
  Object.values(api).forEach((fn) => fn.mockReset())
  api.listTakes.mockResolvedValue({ takes: [] })
  api.emotionTags.mockResolvedValue({ groups: [] })
})

afterEach(() => {
  resetStudioPendingState()
  vi.useRealTimers()
})

describe('studio store 项目与加载', () => {
  it('loads project list and creates a project', async () => {
    const store = useStudioStore()
    api.listProjects.mockResolvedValueOnce({
      projects: [{ id: 'p1', title: '项目一', lineCount: 2, createdAt: '', updatedAt: '' }],
    })
    await store.loadProjects()
    expect(store.projects).toHaveLength(1)
    expect(store.loading).toBe(false)

    const created = detail({ title: '新项目' })
    api.createProject.mockResolvedValueOnce(created)
    api.listTakes.mockResolvedValueOnce({ takes: [] })
    api.listProjects.mockResolvedValueOnce({ projects: [] })
    await store.createProject('新项目', '第一句。')
    expect(api.createProject).toHaveBeenCalledWith({ title: '新项目', text: '第一句。' })
    expect(store.project?.title).toBe('新项目')
    expect(store.selectedLineId).toBe('l1')
    expect(store.takesLineId).toBe('l1')
  })

  it('loads emotion groups once', async () => {
    const store = useStudioStore()
    api.emotionTags.mockResolvedValueOnce({
      groups: [{ label: '基础情绪', tags: ['开心'] }],
    })
    await store.loadEmotionGroups()
    await store.loadEmotionGroups()
    expect(api.emotionTags).toHaveBeenCalledTimes(1)
    expect(store.emotionGroups[0].tags).toEqual(['开心'])
  })

  it('opens, closes and deletes projects', async () => {
    const store = await openWith(detail({ lines: [line(), line({ id: 'l2', idx: 1 })] }))
    expect(store.selectedLineId).toBe('l1')
    expect(store.narratorRole?.name).toBe('旁白')
    expect(store.renderableCount).toBe(0)
    api.deleteProject.mockResolvedValueOnce({ ok: true })
    await store.deleteProject('p1')
    expect(store.project).toBeNull()
    store.closeProject()
    expect(store.selectedLineId).toBeNull()
  })
})

describe('studio store 参数防抖保存', () => {
  it('optimistically updates params and sends one PATCH after the debounce', async () => {
    vi.useFakeTimers()
    const store = await openWith()
    const next: StudioLineParams = { ...line().params, pitchSt: 2 }
    api.patchLine.mockResolvedValueOnce(line({ params: next, status: 'stale' }))

    store.queueParamsSave('l1', next)
    expect(store.selectedLine?.params.pitchSt).toBe(2)
    expect(store.selectedLine?.status).toBe('stale')
    expect(api.patchLine).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(STUDIO_PATCH_DEBOUNCE_MS - 1)
    expect(api.patchLine).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    await vi.runOnlyPendingTimersAsync()
    expect(api.patchLine).toHaveBeenCalledTimes(1)
    expect(api.patchLine).toHaveBeenCalledWith('l1', { params: next })
  })

  it('coalesces rapid edits and sends only the last params', async () => {
    vi.useFakeTimers()
    const store = await openWith()
    const first: StudioLineParams = { ...line().params, pitchSt: 1 }
    const second: StudioLineParams = { ...line().params, pitchSt: -2 }
    api.patchLine.mockResolvedValueOnce(line({ params: second, status: 'stale' }))
    store.queueParamsSave('l1', first)
    await vi.advanceTimersByTimeAsync(200)
    store.queueParamsSave('l1', second)
    await vi.advanceTimersByTimeAsync(STUDIO_PATCH_DEBOUNCE_MS)
    await vi.runOnlyPendingTimersAsync()
    expect(api.patchLine).toHaveBeenCalledTimes(1)
    expect(api.patchLine.mock.calls[0][1]).toEqual({ params: second })
  })

  it('flushPendingSave returns false and records the error when PATCH fails', async () => {
    const store = await openWith()
    api.patchLine.mockRejectedValueOnce(new Error('bad params'))
    store.queueParamsSave('l1', { ...line().params, pitchSt: 1 })
    const ok = await store.flushPendingSave()
    expect(ok).toBe(false)
    expect(store.lastSaveError).toBe('bad params')
    expect(store.saving).toBe(false)
    // 清除后恢复正常
    expect(await store.flushPendingSave()).toBe(true)
  })

  it('keeps status untouched when a not-yet-generated line is edited', async () => {
    const store = await openWith(
      detail({
        lines: [line({ status: 'pending', audioKey: '', audioUrl: null, durationMs: 0 })],
      }),
    )
    store.queueParamsSave('l1', { ...line().params, rate: 1.2 })
    expect(store.selectedLine?.status).toBe('pending')
    resetStudioPendingState()
  })
})

describe('studio store 渲染/历史/导出', () => {
  it('flushes pending params before render and reloads takes', async () => {
    const store = await openWith()
    api.patchLine.mockResolvedValueOnce(line({ status: 'stale' }))
    const rendered = line({ audioKey: 'b'.repeat(32) })
    api.renderLine.mockResolvedValueOnce(rendered)
    api.listTakes.mockResolvedValueOnce({ takes: [take({ id: 't2', cacheKey: rendered.audioKey })] })
    store.queueParamsSave('l1', { ...line().params, pitchSt: 2 })
    const result = await store.renderLine('l1', true)
    expect(api.patchLine).toHaveBeenCalledWith('l1', {
      params: { ...line().params, pitchSt: 2 },
    })
    expect(api.renderLine).toHaveBeenCalledWith('l1', { force: true })
    expect(result.audioKey).toBe('b'.repeat(32))
    expect(store.selectedLineId).toBe('l1')
    expect(store.takes[0].id).toBe('t2')
  })

  it('refuses to render when the pending params save fails', async () => {
    const store = await openWith()
    api.patchLine.mockRejectedValueOnce(new Error('参数不合法'))
    store.queueParamsSave('l1', { ...line().params, pitchSt: 99 })
    await expect(store.renderLine('l1')).rejects.toThrow('参数不合法')
    expect(api.renderLine).not.toHaveBeenCalled()
  })

  it('polls a batch render job to completion and refreshes the project', async () => {
    vi.useFakeTimers()
    const store = await openWith()
    api.renderProject.mockResolvedValueOnce({ jobId: 'j1', total: 1 })
    api.getJob
      .mockResolvedValueOnce({
        jobId: 'j1',
        projectId: 'p1',
        status: 'running',
        total: 1,
        done: 0,
        failed: 0,
        currentLineId: 'l1',
        errors: [],
        createdAt: '',
      })
      .mockResolvedValueOnce({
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
    api.getProject.mockResolvedValueOnce(detail({ lines: [line({ audioKey: 'c'.repeat(32) })] }))
    const promise = store.renderProject()
    await vi.advanceTimersByTimeAsync(400)
    await vi.runAllTimersAsync()
    const job = await promise
    expect(api.renderProject).toHaveBeenCalledWith('p1', { staleOnly: true, force: false })
    expect(api.getJob).toHaveBeenCalledTimes(2)
    expect(job.status).toBe('done')
    expect(store.job?.status).toBe('done')
    expect(api.getProject).toHaveBeenCalledWith('p1')
  })

  it('exports with the requested format and keeps the download result', async () => {
    const store = await openWith()
    const exported = {
      exportId: 'e1',
      projectId: 'p1',
      format: 'wav' as const,
      fileName: 'e1.wav',
      downloadUrl: '/api/studio/exports/e1/download',
      srtUrl: '/api/studio/exports/e1/srt',
      durationMs: 500,
      lineCount: 1,
      createdAt: '',
      timeline: { projectId: 'p1', durationMs: 500, lines: [] },
    }
    api.exportProject.mockResolvedValueOnce(exported)
    api.getProject.mockResolvedValueOnce(detail())
    api.listTakes.mockResolvedValueOnce({ takes: [] })
    const result = await store.exportProject('wav')
    expect(api.exportProject).toHaveBeenCalledWith('p1', { format: 'wav', autoRender: true })
    expect(result).toEqual(exported)
    expect(store.exportResult?.exportId).toBe('e1')
    expect(store.busy).toBe(false)
  })

  it('selects and deletes takes for the selected line', async () => {
    const store = await openWith()
    api.selectTake.mockResolvedValueOnce(line({ audioKey: 'd'.repeat(32) }))
    api.listTakes.mockResolvedValueOnce({ takes: [take({ id: 't-old', selected: true })] })
    await store.selectTake('t-old')
    expect(api.selectTake).toHaveBeenCalledWith('l1', 't-old')
    expect(store.selectedLine?.audioKey).toBe('d'.repeat(32))
    expect(store.takes[0].selected).toBe(true)

    api.deleteTake.mockResolvedValueOnce(line({ status: 'pending', audioKey: '', audioUrl: null }))
    api.listTakes.mockResolvedValueOnce({ takes: [] })
    await store.deleteTake('t-old')
    expect(api.deleteTake).toHaveBeenCalledWith('l1', 't-old')
    expect(store.selectedLine?.status).toBe('pending')
  })

  it('patches text/role/lock and replaces the line', async () => {
    const store = await openWith()
    api.patchLine.mockResolvedValueOnce(line({ text: '改过的。', status: 'stale' }))
    await store.saveText('l1', '改过的。')
    expect(api.patchLine).toHaveBeenCalledWith('l1', { text: '改过的。' })
    expect(store.selectedLine?.text).toBe('改过的。')

    api.patchLine.mockResolvedValueOnce(line({ roleId: null }))
    await store.changeLineRole('l1', null)
    expect(api.patchLine).toHaveBeenLastCalledWith('l1', { roleId: null })

    api.patchLine.mockResolvedValueOnce(line({ locked: true }))
    await store.toggleLock('l1')
    expect(api.patchLine).toHaveBeenLastCalledWith('l1', { locked: true })
  })
})

describe('studio store M2（标注/样本/取消/缓存）', () => {
  it('labels the project, stores the result and refreshes the detail', async () => {
    const store = await openWith()
    const llmRole = role({ id: 'r-ai', name: 'AI 角色', source: 'llm' })
    const labelResult = {
      updated: 1,
      createdRoles: [llmRole],
      failed: [{ lineId: 'missing', reason: '不存在' }],
      skippedLocked: 2,
    }
    api.labelProject.mockResolvedValueOnce(labelResult)
    const refreshed = detail({
      roles: [role(), llmRole],
      lines: [line({ roleId: 'r-ai', roleSource: 'llm' })],
    })
    api.getProject.mockResolvedValueOnce(refreshed)
    const result = await store.labelProject()
    expect(api.labelProject).toHaveBeenCalledWith('p1', {})
    expect(result).toEqual(labelResult)
    expect(store.labelResult).toEqual(labelResult)
    expect(store.project?.lines[0].roleSource).toBe('llm')
    expect(store.labeling).toBe(false)

    api.labelProject.mockResolvedValueOnce({ ...labelResult, updated: 0 })
    api.getProject.mockResolvedValueOnce(refreshed)
    await store.labelProject(['l1'])
    expect(api.labelProject).toHaveBeenLastCalledWith('p1', { lineIds: ['l1'] })
  })

  it('generates, uploads, dedupes and selects role samples', async () => {
    const store = await openWith()
    const sample = {
      sampleId: 's1',
      audioUrl: '/api/studio/samples/s1/audio',
      durationMs: 5000,
    }
    const sample2 = {
      sampleId: 's2',
      audioUrl: '/api/studio/samples/s2/audio',
      durationMs: 6000,
    }
    api.designRoleSamples.mockResolvedValueOnce({ roleId: 'r-li', samples: [sample] })
    const generated = await store.generateRoleSamples('r-li', { count: 2, text: '试音。' })
    expect(api.designRoleSamples).toHaveBeenCalledWith('r-li', { count: 2, text: '试音。' })
    expect(generated).toEqual([sample])
    expect(store.roleSamples['r-li']).toEqual([sample])
    expect(store.sampleBusyRoleId).toBeNull()

    api.uploadRoleSample.mockResolvedValueOnce(sample2)
    await store.uploadRoleSample('r-li', 'data:audio/wav;base64,AAAA', 'v.wav')
    expect(api.uploadRoleSample).toHaveBeenCalledWith('r-li', {
      dataBase64: 'data:audio/wav;base64,AAAA',
      filename: 'v.wav',
    })
    expect(store.roleSamples['r-li']).toEqual([sample, sample2])

    const cloned = role({ id: 'r-li', voiceMode: 'voiceclone', voiceId: 'r-li' })
    api.selectRoleSample.mockResolvedValueOnce(cloned)
    api.getProject.mockResolvedValueOnce(detail({ roles: [role(), cloned] }))
    const selected = await store.selectRoleSample('r-li', 's1')
    expect(api.selectRoleSample).toHaveBeenCalledWith('r-li', { sampleId: 's1' })
    expect(selected.voiceMode).toBe('voiceclone')
    expect(store.roleSamples['r-li']).toEqual([sample2])
    expect(store.project?.roles[1].voiceMode).toBe('voiceclone')
    expect(store.sampleBusyRoleId).toBeNull()
  })

  it('cancels the running job and treats cancelled as terminal', async () => {
    const store = await openWith()
    const cancelledJob = {
      jobId: 'j1',
      projectId: 'p1',
      status: 'cancelled' as const,
      total: 2,
      done: 1,
      failed: 0,
      currentLineId: '',
      errors: [],
      createdAt: '',
    }
    api.renderProject.mockResolvedValueOnce({ jobId: 'j1', total: 2 })
    api.getJob
      .mockResolvedValueOnce({
        ...cancelledJob,
        status: 'running',
        done: 0,
      })
      .mockResolvedValueOnce(cancelledJob)
    api.cancelJob.mockResolvedValueOnce(cancelledJob)
    api.getProject.mockResolvedValueOnce(detail())
    const promise = store.renderProject()
    await vi.waitFor(() => {
      expect(api.getJob).toHaveBeenCalled()
    })
    const job = await store.cancelJob()
    expect(api.cancelJob).toHaveBeenCalledWith('j1')
    expect(job?.status).toBe('cancelled')
    const result = await promise
    expect(result.status).toBe('cancelled')
    expect(store.job?.done).toBe(1)
  })

  it('clears the studio cache and passes autoRender through on export', async () => {
    const store = await openWith()
    api.clearCache.mockResolvedValueOnce({ removedFiles: 3, freedBytes: 2048 })
    const cleared = await store.clearCache()
    expect(api.clearCache).toHaveBeenCalledTimes(1)
    expect(cleared).toEqual({ removedFiles: 3, freedBytes: 2048 })
    expect(store.cacheResult).toEqual({ removedFiles: 3, freedBytes: 2048 })
    expect(store.clearingCache).toBe(false)

    const exported = {
      exportId: 'e2',
      projectId: 'p1',
      format: 'wav' as const,
      fileName: 'e2.wav',
      downloadUrl: '/api/studio/exports/e2/download',
      srtUrl: '/api/studio/exports/e2/srt',
      durationMs: 500,
      lineCount: 1,
      createdAt: '',
      timeline: { projectId: 'p1', durationMs: 500, lines: [] },
    }
    api.exportProject.mockResolvedValueOnce(exported)
    api.getProject.mockResolvedValueOnce(detail())
    await store.exportProject('wav', false)
    expect(api.exportProject).toHaveBeenCalledWith('p1', {
      format: 'wav',
      autoRender: false,
    })
    expect(store.exportResult?.srtUrl).toBe('/api/studio/exports/e2/srt')
  })
})
