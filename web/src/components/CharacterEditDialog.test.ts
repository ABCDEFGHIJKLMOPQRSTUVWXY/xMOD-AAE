// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const settingsStub = vi.hoisted(() => ({
  driverVoices: vi.fn(async () => ({
    id: 'edge-tts',
    defaultNarratorVoice: '',
    voices: [{ name: 'zh-CN-XiaoxiaoNeural' }, { name: 'zh-CN-YunxiNeural' }],
  })),
  previewVoice: vi.fn(async () => ({
    chunkId: 'c1',
    url: '/api/audio/cache/c1',
    format: 'mp3',
    durationMs: 900,
    cached: true,
  })),
}))
const uiStub = vi.hoisted(() => ({ notify: vi.fn(), reportError: vi.fn() }))

vi.mock('../stores/settings', () => ({ useSettingsStore: () => settingsStub }))
vi.mock('../stores/ui', () => ({ useUiStore: () => uiStub }))

import CharacterEditDialog from './CharacterEditDialog.vue'

const character = {
  id: 1,
  book_id: 'b1',
  name: '张三',
  gender: '男',
  age_group: '青年',
  personality: [],
  role_type: '主角',
  speaking_style: '',
  summary: '',
  voice_id: 'zh-CN-XiaoxiaoNeural',
  profile_json: '{}',
  created_at: null,
  driver: 'edge-tts',
  voice_params: null,
  canonical_name: null,
  first_seen: null,
  last_seen: null,
  appearance_count: 1,
  status: null,
  pinned: 0,
  aliases: [],
}

beforeEach(() => {
  settingsStub.previewVoice.mockClear()
  uiStub.notify.mockClear()
  uiStub.reportError.mockClear()
  vi.spyOn(window.HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
  vi.spyOn(window.HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined)
})

describe('CharacterEditDialog', () => {
  it('saves the edited name, driver and voice', async () => {
    const wrapper = mount(CharacterEditDialog, {
      props: {
        character,
        drivers: [{ id: 'edge-tts', voiceCount: 2, defaultNarratorVoice: '' }],
        currentDriver: 'edge-tts',
      },
    })
    await flushPromises()
    await wrapper.get('#char-name').setValue('张三丰')
    await wrapper.get('#char-voice').setValue('zh-CN-YunxiNeural')
    await wrapper
      .findAll('button')
      .find((node) => node.text() === '保存')!
      .trigger('click')

    expect(wrapper.emitted('save')?.[0]?.[0]).toEqual({
      name: '张三丰',
      driver: 'edge-tts',
      voiceId: 'zh-CN-YunxiNeural',
    })
  })

  it('blocks empty names and previews without touching body playback', async () => {
    const wrapper = mount(CharacterEditDialog, {
      props: {
        character,
        drivers: [{ id: 'edge-tts', voiceCount: 2, defaultNarratorVoice: '' }],
        currentDriver: 'edge-tts',
      },
    })
    await flushPromises()
    await wrapper.get('#char-name').setValue('   ')
    await wrapper
      .findAll('button')
      .find((node) => node.text() === '保存')!
      .trigger('click')
    expect(wrapper.emitted('save')).toBeUndefined()
    expect(wrapper.text()).toContain('角色名不能为空')

    await wrapper
      .findAll('button')
      .find((node) => node.text() === '试听')!
      .trigger('click')
    await flushPromises()
    expect(settingsStub.previewVoice).toHaveBeenCalledWith(
      expect.objectContaining({ voiceId: 'zh-CN-XiaoxiaoNeural', driver: 'edge-tts' }),
    )
    expect(uiStub.notify).toHaveBeenCalledWith('success', expect.stringContaining('试听'))
  })
})
