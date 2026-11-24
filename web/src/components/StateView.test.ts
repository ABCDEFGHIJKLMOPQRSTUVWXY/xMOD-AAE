// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import StateView from './StateView.vue'
import type { ErrorInfo } from '../app/errors'

function errorInfo(overrides: Partial<ErrorInfo> = {}): ErrorInfo {
  return {
    code: 'provider_unavailable',
    kind: 'provider',
    title: '模型/语音服务不可用',
    message: '上游返回 502',
    retryable: true,
    entityId: null,
    status: 502,
    ...overrides,
  }
}

describe('StateView', () => {
  it('renders loading and empty states', () => {
    const loading = mount(StateView, { props: { phase: 'loading', loadingText: '正在读取…' } })
    expect(loading.text()).toContain('正在读取…')

    const empty = mount(StateView, { props: { phase: 'empty', emptyText: '书架为空' } })
    expect(empty.text()).toContain('书架为空')
  })

  it('renders errors and emits retry only when retryable', async () => {
    const retryable = mount(StateView, {
      props: { phase: 'error', error: errorInfo() },
    })
    expect(retryable.text()).toContain('模型/语音服务不可用')
    expect(retryable.text()).toContain('provider_unavailable')

    const button = retryable.get('button.retry')
    await button.trigger('click')
    expect(retryable.emitted('retry')).toHaveLength(1)

    const fatal = mount(StateView, {
      props: { phase: 'error', error: errorInfo({ retryable: false }) },
    })
    expect(fatal.find('button.retry').exists()).toBe(false)
  })

  it('honours an explicit retryable override', () => {
    const forced = mount(StateView, {
      props: { phase: 'error', error: errorInfo({ retryable: false }), retryable: true },
    })
    expect(forced.find('button.retry').exists()).toBe(true)
  })
})
