// 分析任务阶段文案（P4-04）：把契约 phase 映射成用户能理解的标签与说明。
//
// 约定：cancelling ≠ cancelled；partial/interrupted 都不是「完成」；
// completed 只表示目标范围达到完成条件，不代表每个角色都高置信度。
export type PhaseTone = 'info' | 'success' | 'warning' | 'error'

export interface PhaseMeta {
  label: string
  tone: PhaseTone
  detail: string
}

export const PHASE_META: Record<string, PhaseMeta> = {
  queued: {
    label: '排队中',
    tone: 'info',
    detail: '任务已登记，等待执行槽空闲。刷新页面不会丢任务。',
  },
  running: {
    label: '分析中',
    tone: 'info',
    detail: '正在逐块分析。可随时取消；取消只停止后续块，已发布结果不删除。',
  },
  cancelling: {
    label: '取消中',
    tone: 'warning',
    detail: '已请求取消，等待当前块处理完并退出线程；此时不是「已取消」。',
  },
  completed: {
    label: '已完成',
    tone: 'success',
    detail: '目标范围全部完成。',
  },
  partial: {
    label: '部分完成',
    tone: 'warning',
    detail: '达到传播/费用上限，后续块已标记 stale：旧结果仍可阅读，但不能作为新分析输入。可继续分析。',
  },
  failed: {
    label: '失败',
    tone: 'error',
    detail: '任务执行失败；此前发布的有效结果不受影响。查看错误后可重试。',
  },
  cancelled: {
    label: '已取消',
    tone: 'warning',
    detail: '用户取消了任务，本次未覆盖全部分析目标。可重新开始。',
  },
  interrupted: {
    label: '已中断',
    tone: 'error',
    detail: '服务退出或进程异常导致任务中断；为避免重复计费不会自动重跑，需要你显式继续。',
  },
}

const ACTIVE = new Set(['queued', 'running', 'cancelling'])
const TERMINAL = new Set(['completed', 'partial', 'failed', 'cancelled', 'interrupted'])

export function describePhase(phase: string | null | undefined): PhaseMeta | null {
  if (!phase) return null
  return PHASE_META[phase] ?? null
}

export function isActivePhase(phase: string | null | undefined): boolean {
  return !!phase && ACTIVE.has(phase)
}

export function isTerminalPhase(phase: string | null | undefined): boolean {
  return !!phase && TERMINAL.has(phase)
}

export function progressPercent(current: number | null | undefined, total: number | null | undefined): number {
  const done = Number(current ?? 0)
  const all = Number(total ?? 0)
  if (!Number.isFinite(done) || !Number.isFinite(all) || all <= 0) return 0
  return Math.max(0, Math.min(100, Math.round((done / all) * 100)))
}

/** 书架上的分析状态短标签：null = 从未分析（与「失败」区分）。 */
export const BOOK_ANALYSIS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '分析中',
  cancelling: '取消中',
  completed: '已分析',
  partial: '部分完成',
  failed: '分析失败',
  cancelled: '已取消',
  interrupted: '分析中断',
}

export function bookAnalysisLabel(state: string | null | undefined): string {
  if (!state) return '未分析'
  return BOOK_ANALYSIS_LABELS[state] ?? state
}

export function bookAnalysisTone(state: string | null | undefined): PhaseTone | 'none' {
  if (!state) return 'none'
  const meta = PHASE_META[state]
  return meta ? meta.tone : 'info'
}
