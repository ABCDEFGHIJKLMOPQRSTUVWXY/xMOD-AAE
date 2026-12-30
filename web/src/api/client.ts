// API 客户端：token 注入 + 契约版本 + 统一错误处理。
//
// 后端一次性 token 由 run.py 以 '?token=' 拼在首页 URL 上；这里在启动时吸收
// 一次并持久化到 localStorage，之后所有请求走 X-Auth-Token 头。
// 每个请求都带 X-Contract-Version，服务端不兼容时直接 409 contract_mismatch。
import { CONTRACT_VERSION } from './types'

const TOKEN_KEY = 'xmod-aae.token'
const CLIENT_KEY = 'xmod-aae.client-id'

export function captureToken(): void {
  const params = new URLSearchParams(window.location.search)
  const token = params.get('token')
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
    // 清除地址栏明文 token（保留 hash，便于路由状态）
    const url = new URL(window.location.href)
    url.searchParams.delete('token')
    window.history.replaceState({}, '', url.toString())
  }
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) ?? ''
}

/**
 * 标签页标识（P3-06/P4-07 单活动标签页）：按**标签页**隔离，首次访问生成。
 *
 * 必须用 sessionStorage：localStorage 会被同一浏览器的所有标签页共享，
 * 服务端就把两个标签页当成同一个客户端——两个标签页会同时出声，而且永远
 * 不会出现「另一标签页正在控制播放 / 接管播放」。sessionStorage 按标签页
 * 隔离，同时能跨刷新保留，所以刷新后仍持有播放控制权。
 */
export function getClientId(): string {
  let id = sessionStorage.getItem(CLIENT_KEY)
  if (!id) {
    const bytes = new Uint8Array(8)
    crypto.getRandomValues(bytes)
    id = Array.from(bytes)
      .map((byte) => byte.toString(16).padStart(2, '0'))
      .join('')
    sessionStorage.setItem(CLIENT_KEY, id)
    // 旧版本把它写在 localStorage 里：留着只会让后续判断误以为“同一客户端”。
    localStorage.removeItem(CLIENT_KEY)
  }
  return id
}

export interface ApiErrorBody {
  code?: string
  message?: string
  retryable?: boolean
  entityId?: string | null
  detail?: string
}

export class ApiError extends Error {
  status: number
  code: string
  retryable: boolean
  /** 服务端是否显式给了 retryable（缺省时由错误码语义补全）。 */
  retryableExplicit: boolean
  entityId: string | null

  constructor(status: number, body: ApiErrorBody) {
    const message = body.message ?? body.detail ?? String(status)
    super(message)
    this.status = status
    this.code = body.code ?? (status === 401 ? 'unauthorized' : 'internal')
    this.retryableExplicit = typeof body.retryable === 'boolean'
    this.retryable = body.retryable ?? false
    this.entityId = body.entityId ?? null
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    'X-Auth-Token': getToken(),
    'X-Contract-Version': String(CONTRACT_VERSION),
    'X-Client-Id': getClientId(),
    ...((init?.headers as Record<string, string>) ?? {}),
  }
  if (init?.body && !(init.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
  }
  let res: Response
  try {
    res = await fetch('/api' + path, { ...init, headers })
  } catch {
    // fetch 抛异常 = 服务未启动/网络中断，不是 HTTP 错误；统一成 code=network，
    // 让页面按「可重试」处理，而不是显示 undefined。
    throw new ApiError(0, {
      code: 'network',
      message: '无法连接本地服务：请确认服务仍在运行，然后重试。',
      retryable: true,
    })
  }
  if (!res.ok) {
    let body: ApiErrorBody = { detail: res.statusText }
    try {
      const parsed = await res.json()
      if (parsed && typeof parsed === 'object') {
        body = parsed as ApiErrorBody
      }
    } catch {
      /* 非 JSON 错误体，保留 statusText */
    }
    throw new ApiError(res.status, body)
  }
  return (await res.json()) as T
}

/** 给音频/媒体 URL 附加 token 与契约版本（<audio src> 不能带自定义请求头）。 */
export function withToken(url: string): string {
  const parsed = new URL(url, window.location.origin)
  parsed.searchParams.set('token', getToken())
  // <audio src> 和 EventSource 一样发不出自定义请求头，契约版本只能走查询参数
  // （服务端版本守卫同样读 `contract`）。缺了它媒体请求一律被 409 拒绝，
  // 浏览器只会报「Failed to load because no supported source was found」
  // —— 试听与正文播放会全部无声。
  parsed.searchParams.set('contract', String(CONTRACT_VERSION))
  return parsed.toString()
}

export async function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export async function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'PUT',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export async function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'PATCH',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export async function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

export async function apiUpload<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body: form })
}