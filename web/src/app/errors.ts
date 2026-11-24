// 统一错误映射（P4-01）：HTTP / 网络 / 未知异常 → 面向用户的 ErrorInfo。
//
// 契约 §7 的错误信封 {code, message, retryable, entityId} 是唯一事实来源；
// 本模块只做展示层映射（标题、类别、是否给重试按钮），不改写服务端 message，
// 也不在这里拼接凭据或请求体。
import { ApiError } from '../api/client'

export type ErrorKind =
  | 'network'
  | 'unauthorized'
  | 'contract'
  | 'conflict'
  | 'not_found'
  | 'invalid'
  | 'provider'
  | 'internal'
  | 'unknown'

export interface ErrorInfo {
  code: string
  kind: ErrorKind
  /** 面向用户的短标题（不含服务端错误详情）。 */
  title: string
  /** 面向用户的说明，优先使用服务端 message。 */
  message: string
  /** 是否值得提供「重试」按钮（契约 code 与 body.retryable 共同决定）。 */
  retryable: boolean
  entityId: string | null
  status: number
}

interface CodeView {
  title: string
  kind: ErrorKind
  retryable: boolean
}

const CODE_VIEWS: Record<string, CodeView> = {
  invalid_request: { title: '请求不合法', kind: 'invalid', retryable: false },
  unauthorized: { title: '未授权', kind: 'unauthorized', retryable: false },
  not_found: { title: '资源不存在', kind: 'not_found', retryable: false },
  conflict: { title: '操作冲突', kind: 'conflict', retryable: true },
  contract_mismatch: { title: '页面与服务端版本不一致', kind: 'contract', retryable: false },
  provider_unavailable: { title: '模型/语音服务不可用', kind: 'provider', retryable: true },
  provider_timeout: { title: '模型/语音服务超时', kind: 'provider', retryable: true },
  internal: { title: '服务内部错误', kind: 'internal', retryable: true },
  cancelled: { title: '操作已取消', kind: 'unknown', retryable: false },
  network: { title: '无法连接本地服务', kind: 'network', retryable: true },
}

const STATUS_VIEWS: Record<number, CodeView> = {
  400: CODE_VIEWS.invalid_request,
  401: CODE_VIEWS.unauthorized,
  404: CODE_VIEWS.not_found,
  409: CODE_VIEWS.conflict,
  500: CODE_VIEWS.internal,
  502: CODE_VIEWS.provider_unavailable,
  504: CODE_VIEWS.provider_timeout,
}

const UNKNOWN_TITLE = '未知错误'

function fallbackView(status: number): CodeView {
  if (STATUS_VIEWS[status]) return STATUS_VIEWS[status]
  if (status === 0) return CODE_VIEWS.network
  return { title: UNKNOWN_TITLE, kind: 'unknown', retryable: status >= 500 }
}

function cleanMessage(message: string, fallback: string): string {
  const text = (message || '').trim()
  if (!text) return fallback
  // 服务端契约要求 message 不含凭据/堆栈；这里只做长度上限，防止整页报错被撑爆。
  return text.length > 400 ? text.slice(0, 400) + '…' : text
}

/** 把任意异常收敛为可渲染、可判定是否重试的 ErrorInfo。 */
export function describeError(error: unknown): ErrorInfo {
  if (error instanceof ApiError) {
    const view = CODE_VIEWS[error.code] ?? fallbackView(error.status)
    return {
      code: error.code,
      kind: view.kind,
      title: view.title,
      message: cleanMessage(error.message, view.title),
      // 服务端显式给了 retryable 就以它为准；缺省时用错误码的默认语义。
      retryable: error.retryableExplicit ? error.retryable : view.retryable,
      entityId: error.entityId,
      status: error.status,
    }
  }
  if (error instanceof Error) {
    return {
      code: 'unknown',
      kind: 'unknown',
      title: UNKNOWN_TITLE,
      message: cleanMessage(error.message, '操作失败，请重试。'),
      retryable: true,
      entityId: null,
      status: -1,
    }
  }
  return {
    code: 'unknown',
    kind: 'unknown',
    title: UNKNOWN_TITLE,
    message: typeof error === 'string' ? cleanMessage(error, '操作失败，请重试。') : '操作失败，请重试。',
    retryable: true,
    entityId: null,
    status: -1,
  }
}

/** 网络层失败（服务未启动、被防火墙拦截、断网）。 */
export function isOfflineError(error: unknown): boolean {
  return describeError(error).kind === 'network'
}

/** 一行可读文本（通知/状态条用）。 */
export function errorSummary(info: ErrorInfo): string {
  return info.message && info.message !== info.title ? `${info.title}：${info.message}` : info.title
}
