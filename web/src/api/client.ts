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

/** 标签页标识（P3-06 单活动标签页）：首次访问生成并持久化。 */
export function getClientId(): string {
  let id = localStorage.getItem(CLIENT_KEY)
  if (!id) {
    const bytes = new Uint8Array(8)
    crypto.getRandomValues(bytes)
    id = Array.from(bytes)
      .map((byte) => byte.toString(16).padStart(2, '0'))
      .join('')
    localStorage.setItem(CLIENT_KEY, id)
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
  entityId: string | null

  constructor(status: number, body: ApiErrorBody) {
    const message = body.message ?? body.detail ?? String(status)
    super(message)
    this.status = status
    this.code = body.code ?? (status === 401 ? 'unauthorized' : 'internal')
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
  const res = await fetch('/api' + path, { ...init, headers })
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

export async function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

export async function apiUpload<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body: form })
}