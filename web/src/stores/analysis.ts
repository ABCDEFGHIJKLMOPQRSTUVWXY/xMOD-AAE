// 角色分析 store：start/reanalyze/cancel/status + 断线时的轮询兜底。
//
// 状态双层：state 是旧 5 态（兼容），phase 是完整生命周期（queued/running/
// cancelling/completed/partial/failed/cancelled/interrupted）。类型来自契约
// 产物 AnalysisStatus / AnalysisStatusEvent。
//
// P4-01 起：SSE 是主通道，只有实时连接断开时才轮询（不再同时 SSE + 轮询）。
// 新旧任务判定统一走 app/events 的 mergeAnalysisStatus（旧 job 终态不覆盖新任务）。
import { defineStore } from 'pinia'
import { describeError } from '../app/errors'
import { isActivePhase, isTerminalPhase } from '../app/analysisPhases'
import { mergeAnalysisStatus } from '../app/events'
import { apiGet, apiPost } from '../api/client'
import type {
  AnalysisStartResponse,
  AnalysisStatus,
  AnalysisStatusEvent,
} from '../api/types'
import { useUiStore } from './ui'

interface AnalysisState {
  status: AnalysisStatus
  polling: boolean
  timer: number | null
}

export const useAnalysisStore = defineStore('analysis', {
  state: (): AnalysisState => ({
    status: { state: 'idle' },
    polling: false,
    timer: null,
  }),

  getters: {
    running: (s) => s.status.phase ? isActivePhase(s.status.phase) : s.status.state === 'running',
    /** 是否处于「已请求取消、等线程退出」：不能显示成已停止。 */
    cancelling: (s) => s.status.phase === 'cancelling',
    terminal: (s) =>
      ['completed', 'partial', 'failed', 'cancelled', 'interrupted'].includes(
        String(s.status.phase ?? ''),
      ),
  },

  actions: {
    async refresh(): Promise<AnalysisStatus> {
      const before = this.status
      try {
        const snapshot = await apiGet<AnalysisStatus>('/analysis/status')
        if (this.status === before) this.status = snapshot
      } catch (error) {
        // 状态查询失败不能把界面伪装成 idle（那会让用户以为任务消失）。
        if (this.status.state === 'idle') {
          this.status = { ...this.status, error: describeError(error).message }
        }
      }
      return this.status
    },

    async start(bookId: string): Promise<AnalysisStartResponse> {
      const started = await apiPost<AnalysisStartResponse>('/analysis/start', {
        bookId,
      })
      this.adopt(started)
      this.fallbackToPolling()
      return started
    },

    async reanalyze(
      bookId: string,
      segmentIds: string[],
    ): Promise<AnalysisStartResponse> {
      const started = await apiPost<AnalysisStartResponse>('/analysis/reanalyze', {
        bookId,
        segmentIds,
      })
      this.adopt(started)
      this.fallbackToPolling()
      return started
    },

    /** 启动响应直接落地，避免等下一次事件/轮询才显示新 jobId。 */
    adopt(started: AnalysisStartResponse): void {
      if (this.status.jobId === started.jobId) {
        const { current, total, message } = this.status
        this.status = this.status.phase
          ? { ...started, ...this.status }
          : { ...started, current, total, message }
      } else {
        this.status = { ...started }
      }
    },

    async cancel(): Promise<AnalysisStatus> {
      const before = this.status
      try {
        const snapshot = await apiPost<AnalysisStatus>('/analysis/cancel')
        if (this.status === before) this.status = snapshot
        else if (snapshot.jobId === this.status.jobId) this.applyStatus(snapshot)
      } catch (error) {
        useUiStore().reportError(error, '取消分析失败')
      }
      return this.status
    },

    /** SSE analysis_status：按 jobId/终态规则合并，返回是否被接受。 */
    applyStatus(event: AnalysisStatusEvent | null): boolean {
      const merged = mergeAnalysisStatus(this.status, event)
      if (!merged) return false
      this.status = merged
      if (!this.running) this.stopPolling()
      return true
    },

    /** SSE analysis_progress：只接受当前 job 的进度。 */
    applyProgress(event: {
      jobId: string
      bookId: string
      current: number
      total: number
      message: string
    }): boolean {
      if (this.status.jobId && this.status.jobId !== event.jobId) return false
      if (isTerminalPhase(this.status.phase) || event.current < (this.status.current ?? 0)) return false
      this.status = {
        ...this.status,
        jobId: event.jobId,
        bookId: event.bookId,
        current: event.current,
        total: event.total,
        message: event.message,
      }
      return true
    },

    /** SSE analysis_done：终态事件先到也可能后到，这里只补结果摘要。 */
    applyDone(event: { jobId: string; bookId: string; kind: string; count: number }): void {
      if (this.status.jobId && this.status.jobId !== event.jobId) return
      this.status = {
        ...this.status,
        jobId: event.jobId,
        bookId: event.bookId,
        resultCount: event.count,
      }
      if (this.status.phase === 'partial') {
        useUiStore().notify('warning', this.status.message || '分析部分完成')
      } else {
        useUiStore().notify(
          'success',
          event.kind === 'reanalyze'
            ? `局部重分析完成：${event.count} 个结果`
            : `角色分析完成：${event.count} 个角色`,
        )
      }
    },

    /** 实时连接断开时才开始轮询；连接恢复后 stopPolling。 */
    fallbackToPolling(): void {
      if (!useUiStore().sseConnected) this.beginPolling()
    },

    beginPolling(intervalMs = 1500): void {
      if (this.polling) return
      this.polling = true
      this.timer = window.setInterval(async () => {
        await this.refresh()
        if (!this.running) this.stopPolling()
      }, intervalMs)
    },

    stopPolling(): void {
      this.polling = false
      if (this.timer !== null) {
        window.clearInterval(this.timer)
        this.timer = null
      }
    },
  },
})
