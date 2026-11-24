import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import { describeError, errorSummary, isOfflineError } from './errors'

function apiError(status: number, body: Record<string, unknown>): ApiError {
  return new ApiError(status, body)
}

describe('describeError', () => {
  it('maps contract codes to titles and kinds', () => {
    const unauthorized = describeError(apiError(401, { code: 'unauthorized', message: '令牌无效' }))
    expect(unauthorized.title).toBe('未授权')
    expect(unauthorized.kind).toBe('unauthorized')
    expect(unauthorized.retryable).toBe(false)
    expect(unauthorized.message).toBe('令牌无效')

    const conflict = describeError(apiError(409, { code: 'conflict', message: '已有任务在跑', retryable: false }))
    expect(conflict.kind).toBe('conflict')
    expect(conflict.retryable).toBe(false)

    const provider = describeError(apiError(502, { code: 'provider_unavailable', message: '上游失败' }))
    expect(provider.kind).toBe('provider')
    expect(provider.retryable).toBe(true)

    const explicitNoRetry = describeError(
      apiError(502, { code: 'provider_unavailable', message: '上游失败', retryable: false }),
    )
    expect(explicitNoRetry.retryable).toBe(false)

    const internal = describeError(apiError(500, { code: 'internal', message: '内部错误' }))
    expect(internal.kind).toBe('internal')
    expect(internal.retryable).toBe(true)

    const invalid = describeError(apiError(400, { code: 'invalid_request', message: '参数不合法' }))
    expect(invalid.kind).toBe('invalid')
    expect(invalid.retryable).toBe(false)
  })

  it('keeps entityId and status from the envelope', () => {
    const info = describeError(apiError(404, { code: 'not_found', message: '书籍不存在', entityId: 'b1' }))
    expect(info.entityId).toBe('b1')
    expect(info.status).toBe(404)
    expect(info.kind).toBe('not_found')
  })

  it('treats status 0 as a network error', () => {
    const info = describeError(apiError(0, { code: 'network', message: '无法连接本地服务' }))
    expect(info.kind).toBe('network')
    expect(info.retryable).toBe(true)
    expect(isOfflineError(apiError(0, { code: 'network', message: 'x' }))).toBe(true)
  })

  it('falls back by HTTP status for unknown codes', () => {
    const unknownCode = describeError(apiError(409, { code: 'weird_code', message: '' }))
    expect(unknownCode.kind).toBe('conflict')
    expect(unknownCode.title).toBe('操作冲突')
    const serverError = describeError(apiError(503, { code: 'weird_code', message: '忙' }))
    expect(serverError.retryable).toBe(true)
  })

  it('normalizes plain errors and truncates very long messages', () => {
    const plain = describeError(new Error('x'.repeat(600)))
    expect(plain.code).toBe('unknown')
    expect(plain.retryable).toBe(true)
    expect(plain.message.length).toBe(401)

    const stringError = describeError('炸了')
    expect(stringError.message).toBe('炸了')
    expect(describeError(null).title).toBe('未知错误')
  })

  it('summary joins title and message without duplication', () => {
    const info = describeError(apiError(404, { code: 'not_found', message: '书籍不存在' }))
    expect(errorSummary(info)).toBe('资源不存在：书籍不存在')
    expect(errorSummary({ ...info, message: info.title })).toBe(info.title)
  })
})
