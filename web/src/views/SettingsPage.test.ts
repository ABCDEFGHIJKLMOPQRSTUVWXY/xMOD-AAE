// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const settingsStub = vi.hoisted(() => ({
  values: {
    llm_mode: 'cloud',
    llm_endpoint: 'https://api.example.com/v1/chat/completions',
    llm_model: 'gpt-4o-mini',
    tts_driver: 'edge-tts',
    narrator_driver: '',
    narrator_voice: 'zh-CN-XiaoxiaoNeural',
    ffmpeg_path: '',
    default_speed: '1',
    cache_size_limit_mb: '512',
    budget_tokens: '12000',
    chunk_target_size: '2000',
    chunk_min_size: '800',
    chunk_max_size: '4000',
    overlap_size: '200',
    confidence_threshold: '0.6',
    token_per_char: '1.5',
    active_character_limit: '8',
  } as Record<string, string>,
  hasLlmKey: true,
  hasMimoKey: false,
  drivers: [{ id: 'edge-tts', voiceCount: 2, defaultNarratorVoice: '' }],
  currentDriver: 'edge-tts',
  voices: [] as Array<Record<string, unknown>>,
  stale: false,
  loaded: true,
  load: vi.fn(async () => undefined),
  save: vi.fn(),
  driverVoices: vi.fn(async () => ({
    id: 'edge-tts',
    defaultNarratorVoice: '',
    voices: [{ name: 'zh-CN-XiaoxiaoNeural' }],
  })),
  cacheInfo: vi.fn(async () => ({ dir: 'C:/cache', files: 2, sizeMb: 1.5, maxSizeMb: 512 })),
  clearCache: vi.fn(async () => ({ cleared: 2 })),
  testLlm: vi.fn(async () => ({ ok: true, message: '云端 API 连接成功' })),
  previewVoice: vi.fn(),
}))
const uiStub = vi.hoisted(() => ({ notify: vi.fn(), reportError: vi.fn() }))

vi.mock('../stores/settings', () => ({ useSettingsStore: () => settingsStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))
vi.mock('../api/client', () => ({ withToken: (url: string) => url }))

import SettingsPage from './SettingsPage.vue'

function mounts(): ReturnType<typeof mount> {
  return mount(SettingsPage)
}

beforeEach(() => {
  settingsStub.load.mockClear()
  settingsStub.save.mockReset()
  settingsStub.save.mockResolvedValue({
    applied: ['llm_model'],
    rejected: [],
    settings: { ...settingsStub.values, has_llm_api_key: true, llm_api_key: '' },
  })
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
  settingsStub.values.llm_model = 'gpt-4o-mini'
  settingsStub.hasLlmKey = true
})

describe('SettingsPage', () => {
  it('saves a value entered into a numeric settings input', async () => {
    const wrapper = mounts()
    await flushPromises()
    await wrapper.get('#default-speed').setValue('1.1')
    await wrapper.findAll('button').find((button) => button.text().includes('保存修改'))!.trigger('click')
    await flushPromises()
    expect(settingsStub.save).toHaveBeenCalledWith({ default_speed: 1.1 })
  })

  it('submits only changed keys and clears the typed secret afterwards', async () => {
    const wrapper = mounts()
    await flushPromises()

    await wrapper.get('#llm-model').setValue('qwen2.5')
    await wrapper.get('#llm-key').setValue('sk-secret-value')
    const saveButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('保存修改'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(settingsStub.save).toHaveBeenCalledTimes(1)
    const patch = settingsStub.save.mock.calls[0][0]
    expect(patch).toEqual({ llm_model: 'qwen2.5', llm_api_key: 'sk-secret-value' })
    expect(Object.keys(patch)).not.toContain('llm_endpoint')
    // 保存后表单里的明文密钥必须清空，界面不能继续持有。
    expect((wrapper.get('#llm-key').element as HTMLInputElement).value).toBe('')
    expect(uiStub.notify).toHaveBeenCalledWith('success', '设置已保存')
  })

  it('never reports success when saving fails', async () => {
    settingsStub.save.mockRejectedValueOnce(new Error('写入失败'))
    const wrapper = mounts()
    await flushPromises()

    await wrapper.get('#llm-model').setValue('qwen2.5')
    const saveButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('保存修改'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(uiStub.reportError).toHaveBeenCalled()
    expect(uiStub.notify).not.toHaveBeenCalledWith('success', '设置已保存')
  })

  it('surfaces rejected keys as a warning instead of success', async () => {
    settingsStub.save.mockResolvedValueOnce({
      applied: [],
      rejected: [{ key: 'llm_api_key', code: 'secret_store_unavailable', message: '凭据库不可用' }],
      settings: { ...settingsStub.values, has_llm_api_key: false, llm_api_key: '' },
    })
    const wrapper = mounts()
    await flushPromises()

    await wrapper.get('#llm-key').setValue('sk-x')
    const saveButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('保存修改'))
    await saveButton!.trigger('click')
    await flushPromises()

    expect(uiStub.notify).toHaveBeenCalledWith(
      'warning',
      expect.stringContaining('llm_api_key'),
    )
    expect(uiStub.notify).not.toHaveBeenCalledWith('success', '设置已保存')
  })

  it('clears secrets only when the user asks', async () => {
    const wrapper = mounts()
    await flushPromises()

    const checkbox = wrapper.get('#llm-key + label input[type="checkbox"], label.inline input[type="checkbox"]')
    await checkbox.setValue(true)
    const saveButton = wrapper
      .findAll('button')
      .find((button) => button.text().includes('保存修改'))
    await saveButton!.trigger('click')
    await flushPromises()
    expect(settingsStub.save.mock.calls[0][0]).toEqual({ llm_api_key: '' })
  })
})
