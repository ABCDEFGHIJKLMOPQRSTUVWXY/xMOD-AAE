// 全局界面状态（P4-01）：通知、SSE/在线状态、最近一次错误。
//
// 通知是「用户必须看到」的失败/结果反馈：页面局部错误走 StateView，跨页面
// 的后台结果（分析完成、计划失效、播放冲突）走这里。
import { defineStore } from 'pinia'
import { describeError, errorSummary } from '../app/errors'
import type { ErrorInfo } from '../app/errors'

export type NoticeLevel = 'info' | 'success' | 'warning' | 'error'

export interface Notice {
  id: number
  level: NoticeLevel
  message: string
  code?: string
}

interface UiState {
  notices: Notice[]
  seq: number
  sseConnected: boolean
  online: boolean
  lastError: ErrorInfo | null
}

const MAX_NOTICES = 5
const DEDUPE_WINDOW = 6
const DEDUPE_MS = 4000

export const useUiStore = defineStore('ui', {
  state: (): UiState => ({
    notices: [],
    seq: 0,
    sseConnected: false,
    online: typeof navigator === 'undefined' ? true : navigator.onLine,
    lastError: null,
  }),

  getters: {
    hasError: (s) => s.notices.some((n) => n.level === 'error'),
    degraded: (s) => !s.sseConnected,
  },

  actions: {
    /** 追加一条通知；同一消息在短时间内重复出现只保留一条。 */
    notify(level: NoticeLevel, message: string, code?: string): void {
      const text = (message || '').trim()
      if (!text) return
      const recent = this.notices.slice(-DEDUPE_WINDOW)
      const duplicate = recent.some(
        (n) => n.level === level && n.message === text,
      )
      if (duplicate) return
      this.seq += 1
      this.notices.push({ id: this.seq, level, message: text, code })
      if (this.notices.length > MAX_NOTICES) {
        this.notices.splice(0, this.notices.length - MAX_NOTICES)
      }
      if (typeof window !== 'undefined') {
        const id = this.seq
        window.setTimeout(() => this.dismiss(id), DEDUPE_MS)
      }
    },

    dismiss(id: number): void {
      this.notices = this.notices.filter((n) => n.id !== id)
    },

    clearNotices(): void {
      this.notices = []
    },

    /** 统一的后台错误入口：记 lastError 并弹通知。 */
    reportError(error: unknown, context?: string): ErrorInfo {
      const info = describeError(error)
      this.lastError = info
      const text = context ? `${context}：${errorSummary(info)}` : errorSummary(info)
      this.notify('error', text, info.code)
      return info
    },

    setSseConnected(value: boolean): void {
      if (this.sseConnected === value) return
      this.sseConnected = value
      if (value) {
        this.notify('success', '实时连接已恢复')
      } else {
        this.notify('warning', '实时连接断开，正在改用轮询刷新')
      }
    },

    setOnline(value: boolean): void {
      if (this.online === value) return
      this.online = value
      if (!value) this.notify('warning', '网络已断开：已缓存内容仍可播放')
    },
  },
})
