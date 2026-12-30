// Studio（配音工作台）store：项目/角色/行/生成历史/批量任务/导出。
//
// 关键语义：
// - 参数修改先乐观写回本地行（有音频 → stale），400ms 防抖后 PATCH；
//   flushPendingSave 供「切行 / 试听 / 重生成 / 导出」前强制落盘，失败返回 false；
// - 单句渲染命中缓存不消耗调用；force 走新 take；
// - 批量渲染是后台任务：轮询 /jobs/{id} 到终态后刷新项目。
import { defineStore } from 'pinia'
import { studioApi } from '../api/studio'
import type {
  StudioCacheClearResult,
  StudioEmotionTagGroup,
  StudioExport,
  StudioJob,
  StudioLabelResult,
  StudioLine,
  StudioLineParams,
  StudioProjectDetail,
  StudioProjectSummary,
  StudioRole,
  StudioRoleCreateBody,
  StudioRolePatchBody,
  StudioSample,
  StudioTake,
} from '../api/types'

export const STUDIO_PATCH_DEBOUNCE_MS = 400
const JOB_POLL_MS = 400
const JOB_POLL_MAX_ATTEMPTS = 4500 // 30 分钟上限，防止异常情况下无限轮询

const TERMINAL_JOB_STATES: ReadonlySet<StudioJob['status']> = new Set([
  'done',
  'part',
  'failed',
  'cancelled',
])

let pendingPatch: { lineId: string; params: StudioLineParams } | null = null
let patchTimer: ReturnType<typeof setTimeout> | null = null

/** 测试/卸载清理：丢弃未发送的防抖补丁。 */
export function resetStudioPendingState(): void {
  if (patchTimer !== null) {
    clearTimeout(patchTimer)
    patchTimer = null
  }
  pendingPatch = null
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms)
  })
}

interface StudioState {
  projects: StudioProjectSummary[]
  project: StudioProjectDetail | null
  selectedLineId: string | null
  takes: StudioTake[]
  takesLineId: string | null
  emotionGroups: StudioEmotionTagGroup[]
  loading: boolean
  busy: boolean
  saving: boolean
  labeling: boolean
  job: StudioJob | null
  exportResult: StudioExport | null
  lastSaveError: string | null
  labelResult: StudioLabelResult | null
  roleSamples: Record<string, StudioSample[]>
  sampleBusyRoleId: string | null
  clearingCache: boolean
  cacheResult: StudioCacheClearResult | null
}

export const useStudioStore = defineStore('studio', {
  state: (): StudioState => ({
    projects: [],
    project: null,
    selectedLineId: null,
    takes: [],
    takesLineId: null,
    emotionGroups: [],
    loading: false,
    busy: false,
    saving: false,
    labeling: false,
    job: null,
    exportResult: null,
    lastSaveError: null,
    labelResult: null,
    roleSamples: {},
    sampleBusyRoleId: null,
    clearingCache: false,
    cacheResult: null,
  }),

  getters: {
    selectedLine(state): StudioLine | null {
      return state.project?.lines.find((line) => line.id === state.selectedLineId) ?? null
    },
    narratorRole(state): StudioRole | null {
      return (
        state.project?.roles.find((role) => role.id === state.project?.narratorRoleId) ?? null
      )
    },
    renderableCount(state): number {
      if (!state.project) return 0
      return state.project.lines.filter(
        (line) => !line.locked && (line.status !== 'ok' || !line.audioKey),
      ).length
    },
  },

  actions: {
    replaceLine(line: StudioLine): void {
      if (!this.project) return
      const index = this.project.lines.findIndex((item) => item.id === line.id)
      if (index >= 0) this.project.lines.splice(index, 1, line)
    },

    applyProject(detail: StudioProjectDetail): void {
      this.project = detail
      const exists = detail.lines.some((line) => line.id === this.selectedLineId)
      if (!exists) this.selectedLineId = detail.lines[0]?.id ?? null
    },

    async loadProjects(): Promise<void> {
      this.loading = true
      try {
        const response = await studioApi.listProjects()
        this.projects = response.projects
      } finally {
        this.loading = false
      }
    },

    async loadEmotionGroups(): Promise<void> {
      if (this.emotionGroups.length > 0) return
      const response = await studioApi.emotionTags()
      this.emotionGroups = response.groups
    },

    async createProject(title: string, text: string): Promise<StudioProjectDetail> {
      const detail = await studioApi.createProject({ title, text })
      this.selectedLineId = detail.lines[0]?.id ?? null
      this.project = detail
      this.takes = []
      this.takesLineId = null
      this.job = null
      this.exportResult = null
      this.lastSaveError = null
      this.labelResult = null
      this.roleSamples = {}
      this.sampleBusyRoleId = null
      await this.loadProjects()
      if (this.selectedLineId) await this.loadTakes(this.selectedLineId)
      return detail
    },

    async openProject(projectId: string): Promise<StudioProjectDetail> {
      this.loading = true
      try {
        const detail = await studioApi.getProject(projectId)
        this.selectedLineId = detail.lines[0]?.id ?? null
        this.project = detail
        this.takes = []
        this.takesLineId = null
        this.job = null
        this.exportResult = null
        this.lastSaveError = null
        this.labelResult = null
        this.roleSamples = {}
        this.sampleBusyRoleId = null
        if (this.selectedLineId) await this.loadTakes(this.selectedLineId)
        return detail
      } finally {
        this.loading = false
      }
    },

    closeProject(): void {
      resetStudioPendingState()
      this.project = null
      this.selectedLineId = null
      this.takes = []
      this.takesLineId = null
      this.job = null
      this.exportResult = null
      this.lastSaveError = null
      this.labelResult = null
      this.roleSamples = {}
      this.sampleBusyRoleId = null
    },

    async deleteProject(projectId: string): Promise<void> {
      await studioApi.deleteProject(projectId)
      this.projects = this.projects.filter((item) => item.id !== projectId)
      if (this.project?.id === projectId) this.closeProject()
    },

    async renameProject(title: string): Promise<void> {
      if (!this.project) return
      const detail = await studioApi.patchProject(this.project.id, { title })
      this.project = detail
      await this.loadProjects()
    },

    async selectLine(lineId: string): Promise<void> {
      this.selectedLineId = lineId
      await this.loadTakes(lineId)
    },

    async loadTakes(lineId: string): Promise<void> {
      if (!lineId) {
        this.takes = []
        this.takesLineId = null
        return
      }
      const response = await studioApi.listTakes(lineId)
      if (this.selectedLineId !== lineId) return
      this.takes = response.takes
      this.takesLineId = lineId
    },

    /** 乐观更新本地参数并排 400ms 防抖 PATCH。 */
    queueParamsSave(lineId: string, params: StudioLineParams): void {
      if (!this.project) return
      const line = this.project.lines.find((item) => item.id === lineId)
      if (line) {
        this.replaceLine({
          ...line,
          params,
          status: line.audioKey && line.status === 'ok' ? 'stale' : line.status,
        })
      }
      pendingPatch = { lineId, params }
      if (patchTimer !== null) clearTimeout(patchTimer)
      patchTimer = setTimeout(() => {
        void this.flushPendingSave()
      }, STUDIO_PATCH_DEBOUNCE_MS)
    },

    /** 立即提交未发送的参数补丁；返回是否成功（无补丁时为 true）。 */
    async flushPendingSave(): Promise<boolean> {
      if (patchTimer !== null) {
        clearTimeout(patchTimer)
        patchTimer = null
      }
      const pending = pendingPatch
      pendingPatch = null
      if (!pending) return true
      this.saving = true
      try {
        const updated = await studioApi.patchLine(pending.lineId, {
          params: pending.params,
        })
        this.replaceLine(updated)
        this.lastSaveError = null
        return true
      } catch (error) {
        this.lastSaveError = errorMessage(error)
        return false
      } finally {
        this.saving = false
      }
    },

    async patchLine(
      lineId: string,
      changes: { text?: string; roleId?: string | null; locked?: boolean },
    ): Promise<StudioLine> {
      const updated = await studioApi.patchLine(lineId, changes)
      this.replaceLine(updated)
      return updated
    },

    async saveText(lineId: string, text: string): Promise<StudioLine> {
      await this.flushPendingSave()
      return this.patchLine(lineId, { text })
    },

    async changeLineRole(lineId: string, roleId: string | null): Promise<StudioLine> {
      await this.flushPendingSave()
      return this.patchLine(lineId, { roleId })
    },

    async toggleLock(lineId: string): Promise<StudioLine> {
      const line = this.project?.lines.find((item) => item.id === lineId)
      if (!line) throw new Error('句子不存在')
      await this.flushPendingSave()
      return this.patchLine(lineId, { locked: !line.locked })
    },

    async renderLine(lineId: string, force = false): Promise<StudioLine> {
      const saved = await this.flushPendingSave()
      if (!saved) throw new Error(this.lastSaveError || '保存参数失败')
      const updated = await studioApi.renderLine(lineId, { force })
      this.replaceLine(updated)
      this.selectedLineId = lineId
      await this.loadTakes(lineId)
      return updated
    },

    async renderProject(force = false): Promise<StudioJob> {
      if (!this.project) throw new Error('没有打开的项目')
      const saved = await this.flushPendingSave()
      if (!saved) throw new Error(this.lastSaveError || '保存参数失败')
      const accepted = await studioApi.renderProject(this.project.id, {
        staleOnly: true,
        force,
      })
      this.job = {
        jobId: accepted.jobId,
        projectId: this.project.id,
        status: 'queued',
        total: accepted.total,
        done: 0,
        failed: 0,
        currentLineId: '',
        errors: [],
        createdAt: new Date().toISOString(),
      }
      await this.pollJob(accepted.jobId)
      await this.refreshProject()
      return this.job
    },

    /** 请求取消当前批量任务（进行中的当前句会跑完，之后停止）。 */
    async cancelJob(): Promise<StudioJob | null> {
      if (!this.job) return null
      const job = await studioApi.cancelJob(this.job.jobId)
      this.job = job
      return job
    },

    async pollJob(jobId: string): Promise<void> {
      for (let attempt = 0; attempt < JOB_POLL_MAX_ATTEMPTS; attempt += 1) {
        const job = await studioApi.getJob(jobId)
        this.job = job
        if (TERMINAL_JOB_STATES.has(job.status)) return
        await delay(JOB_POLL_MS)
      }
      throw new Error('渲染任务超时（轮询次数达到上限）')
    },

    async refreshProject(): Promise<void> {
      if (!this.project) return
      const detail = await studioApi.getProject(this.project.id)
      this.applyProject(detail)
      if (this.selectedLineId) await this.loadTakes(this.selectedLineId)
    },

    async exportProject(format: 'mp3' | 'wav', autoRender = true): Promise<StudioExport> {
      if (!this.project) throw new Error('没有打开的项目')
      const saved = await this.flushPendingSave()
      if (!saved) throw new Error(this.lastSaveError || '保存参数失败')
      this.busy = true
      try {
        const result = await studioApi.exportProject(this.project.id, {
          format,
          autoRender,
        })
        this.exportResult = result
        await this.refreshProject()
        return result
      } finally {
        this.busy = false
      }
    },

    async labelProject(lineIds?: string[] | null): Promise<StudioLabelResult> {
      if (!this.project) throw new Error('没有打开的项目')
      const saved = await this.flushPendingSave()
      if (!saved) throw new Error(this.lastSaveError || '保存参数失败')
      this.labeling = true
      try {
        const result = await studioApi.labelProject(
          this.project.id,
          lineIds ? { lineIds } : {},
        )
        this.labelResult = result
        await this.refreshProject()
        return result
      } finally {
        this.labeling = false
      }
    },

    async generateRoleSamples(
      roleId: string,
      payload: { count?: number; text?: string } = {},
    ): Promise<StudioSample[]> {
      this.sampleBusyRoleId = roleId
      try {
        const response = await studioApi.designRoleSamples(roleId, payload)
        this.roleSamples = { ...this.roleSamples, [roleId]: response.samples }
        return response.samples
      } finally {
        this.sampleBusyRoleId = null
      }
    },

    async uploadRoleSample(
      roleId: string,
      dataBase64: string,
      filename = '',
    ): Promise<StudioSample> {
      this.sampleBusyRoleId = roleId
      try {
        const sample = await studioApi.uploadRoleSample(roleId, {
          dataBase64,
          filename,
        })
        const previous = this.roleSamples[roleId] ?? []
        this.roleSamples = {
          ...this.roleSamples,
          [roleId]: [...previous, sample],
        }
        return sample
      } finally {
        this.sampleBusyRoleId = null
      }
    },

    async selectRoleSample(roleId: string, sampleId: string): Promise<StudioRole> {
      this.sampleBusyRoleId = roleId
      try {
        const role = await studioApi.selectRoleSample(roleId, { sampleId })
        const remaining = (this.roleSamples[roleId] ?? []).filter(
          (sample) => sample.sampleId !== sampleId,
        )
        this.roleSamples = { ...this.roleSamples, [roleId]: remaining }
        await this.refreshProject()
        return role
      } finally {
        this.sampleBusyRoleId = null
      }
    },

    async clearCache(): Promise<StudioCacheClearResult> {
      this.clearingCache = true
      try {
        const result = await studioApi.clearCache()
        this.cacheResult = result
        return result
      } finally {
        this.clearingCache = false
      }
    },

    async addRole(payload: StudioRoleCreateBody): Promise<StudioRole> {
      if (!this.project) throw new Error('没有打开的项目')
      const role = await studioApi.createRole(this.project.id, payload)
      await this.refreshProject()
      return role
    },

    async updateRole(roleId: string, changes: StudioRolePatchBody): Promise<StudioRole> {
      const role = await studioApi.patchRole(roleId, changes)
      await this.refreshProject()
      return role
    },

    async deleteRole(roleId: string): Promise<void> {
      await studioApi.deleteRole(roleId)
      await this.refreshProject()
    },

    async selectTake(takeId: string): Promise<void> {
      if (!this.selectedLineId) return
      const line = await studioApi.selectTake(this.selectedLineId, takeId)
      this.replaceLine(line)
      await this.loadTakes(this.selectedLineId)
    },

    async deleteTake(takeId: string): Promise<void> {
      if (!this.selectedLineId) return
      const line = await studioApi.deleteTake(this.selectedLineId, takeId)
      this.replaceLine(line)
      await this.loadTakes(this.selectedLineId)
    },

    async splitProject(text: string): Promise<void> {
      if (!this.project) throw new Error('没有打开的项目')
      const saved = await this.flushPendingSave()
      if (!saved) throw new Error(this.lastSaveError || '保存参数失败')
      const detail = await studioApi.splitProject(this.project.id, { text })
      this.applyProject(detail)
      if (this.selectedLineId) await this.loadTakes(this.selectedLineId)
    },
  },
})
