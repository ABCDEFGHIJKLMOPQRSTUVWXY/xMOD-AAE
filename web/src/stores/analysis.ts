// 角色分析 store：start/reanalyze/cancel/status + 运行中轮询。
import { defineStore } from 'pinia'
import { apiGet, apiPost } from '../api/client'
import type { AnalysisStatus } from '../api/types'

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

    async start(bookId: string): Promise<void> {
      await apiPost('/analysis/start', { bookId })
      await this.refresh()
      this.beginPolling()
    },

    async reanalyze(bookId: string, segmentIds: string[]): Promise<void> {
      await apiPost('/analysis/reanalyze', { bookId, segmentIds })
      await this.refresh()
      this.beginPolling()
    },

    async cancel(): Promise<void> {
      this.status = await apiPost<AnalysisStatus>('/analysis/cancel')
    },

    /** SSE 通知（analysis_status）到达时调用：停止/续轮询。 */
    onStatusEvent(data: { state?: string } | null): void {
      if (!data?.state) return
      this.status.state = data.state as AnalysisStatus['state']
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
