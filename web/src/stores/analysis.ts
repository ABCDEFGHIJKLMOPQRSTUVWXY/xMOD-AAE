// 角色分析 store：start/reanalyze/cancel/status + 运行中轮询。
//
// 状态双层：state 是旧 5 态（兼容），phase 是完整生命周期（queued/running/
// cancelling/completed/partial/failed/cancelled/interrupted）。类型来自契约
// 产物 AnalysisStatus / AnalysisStatusEvent。
import { defineStore } from 'pinia'
import { apiGet, apiPost } from '../api/client'
import type {
  AnalysisStartResponse,
  AnalysisStatus,
  AnalysisStatusEvent,
} from '../api/types'

interface AnalysisState {
  status: AnalysisStatus
  polling: boolean
}

export const useAnalysisStore = defineStore('analysis', {
  state: (): AnalysisState => ({
    status: { state: 'idle' },
    polling: false,
  }),

  actions: {
    async refresh(): Promise<AnalysisStatus> {
      this.status = await apiGet<AnalysisStatus>('/analysis/status')
      return this.status
    },

    async start(bookId: string): Promise<AnalysisStartResponse> {
      const started = await apiPost<AnalysisStartResponse>('/analysis/start', {
        bookId,
      })
      await this.refresh()
      this.beginPolling()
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
      await this.refresh()
      this.beginPolling()
      return started
    },

    async cancel(): Promise<AnalysisStatus> {
      this.status = await apiPost<AnalysisStatus>('/analysis/cancel')
      return this.status
    },

    /** SSE 通知（analysis_status）到达时调用：合并字段并停止/续轮询。 */
    onStatusEvent(data: AnalysisStatusEvent | null): void {
      if (!data || !data.state) return
      // 旧任务的终态事件不得影响新任务（P3-08：任务事件带 jobId）
      const terminal = ['completed', 'partial', 'failed', 'cancelled', 'interrupted']
      if (
        terminal.includes(String(data.phase ?? '')) &&
        data.jobId &&
        this.status.jobId &&
        data.jobId !== this.status.jobId
      ) {
        return
      }
      this.status = { ...this.status, ...data }
      if (this.status.state !== 'running') {
        this.stopPolling()
      }
    },

    beginPolling(intervalMs = 1200): void {
      if (this.polling) return
      this.polling = true
      const timer = window.setInterval(async () => {
        await this.refresh()
        if (this.status.state !== 'running') this.stopPolling()
      }, intervalMs)
      // timer 句柄存起来避免重复
      ;(this as unknown as { _timer?: number })._timer = timer
    },

    stopPolling(): void {
      this.polling = false
      const timer = (this as unknown as { _timer?: number })._timer
      if (timer !== undefined) {
        window.clearInterval(timer)
        ;(this as unknown as { _timer?: number })._timer = undefined
      }
    },
  },
})
