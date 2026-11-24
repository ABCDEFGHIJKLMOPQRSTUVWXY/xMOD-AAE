// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { Character } from '../api/types'
import CharacterPanel from './CharacterPanel.vue'

function character(overrides: Partial<Character> = {}): Character {
  return {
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
    aliases: ['阿三'],
    ...overrides,
  }
}

describe('CharacterPanel', () => {
  it('shows aliases and voice, and emits edit intents', async () => {
    const wrapper = mount(CharacterPanel, {
      props: { characters: [character()] },
    })
    expect(wrapper.text()).toContain('阿三')
    expect(wrapper.text()).toContain('zh-CN-XiaoxiaoNeural')

    const button = (text: string) =>
      wrapper.findAll('button').find((node) => node.text() === text)!
    await button('改名').trigger('click')
    await button('音色').trigger('click')
    await button('试听').trigger('click')
    await button('自动配音').trigger('click')

    expect(wrapper.emitted('rename')?.[0]?.[0]).toMatchObject({ id: 1 })
    expect(wrapper.emitted('edit-voice')?.[0]?.[0]).toMatchObject({ id: 1 })
    expect(wrapper.emitted('preview')?.[0]?.[0]).toMatchObject({ id: 1 })
    expect(wrapper.emitted('auto-assign')).toHaveLength(1)
  })

  it('marks unvoiced characters and disables preview', () => {
    const wrapper = mount(CharacterPanel, {
      props: { characters: [character({ voice_id: '', aliases: [] })] },
    })
    expect(wrapper.text()).toContain('未配音')
    const preview = wrapper
      .findAll('button')
      .find((node) => node.text() === '试听')!
    expect((preview.element as HTMLButtonElement).disabled).toBe(true)
  })
})
