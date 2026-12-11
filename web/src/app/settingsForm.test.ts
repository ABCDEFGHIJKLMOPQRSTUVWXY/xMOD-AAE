import { describe, expect, it } from 'vitest'
import {
  buildSettingsPatch,
  changedSettingKeys,
  SETTINGS_DEFAULTS,
  validateSettings,
} from './settingsForm'
import type { PatchInput } from './settingsForm'

function input(overrides: Partial<PatchInput> = {}): PatchInput {
  return {
    form: { ...SETTINGS_DEFAULTS },
    baseline: { ...SETTINGS_DEFAULTS },
    secrets: { llm_api_key: '', mimo_api_key: '' },
    clear: { llm_api_key: false, mimo_api_key: false },
    voiceParamsText: '',
    baselineVoiceParams: '',
    ...overrides,
  }
}

describe('settings patch', () => {
  it('submits only changed keys and converts numbers', () => {
    const state = input()
    state.form.default_speed = '1.25'
    state.form.llm_model = 'qwen2.5'
    const patch = buildSettingsPatch(state)
    expect(patch).toEqual({ default_speed: 1.25, llm_model: 'qwen2.5' })
    expect(changedSettingKeys(state).sort()).toEqual(['default_speed', 'llm_model'])
  })

  it('sends nothing when nothing changed', () => {
    expect(buildSettingsPatch(input())).toEqual({})
    expect(changedSettingKeys(input())).toEqual([])
  })

  it('submits the reanalysis convergence switch as a string enum', () => {
    const state = input()
    state.form.reanalysis_convergence = 'off'
    expect(buildSettingsPatch(state)).toEqual({ reanalysis_convergence: 'off' })
    expect(changedSettingKeys(state)).toEqual(['reanalysis_convergence'])
  })

  it('implements the three secret states', () => {
    const typed = input({ secrets: { llm_api_key: 'sk-1', mimo_api_key: '' } })
    expect(buildSettingsPatch(typed)).toEqual({ llm_api_key: 'sk-1' })

    const cleared = input({ clear: { llm_api_key: true, mimo_api_key: false } })
    expect(buildSettingsPatch(cleared)).toEqual({ llm_api_key: '' })

    // 清除优先于新值：勾选清除时提交空串。
    const both = input({
      secrets: { llm_api_key: 'sk-2', mimo_api_key: '' },
      clear: { llm_api_key: true, mimo_api_key: false },
    })
    expect(buildSettingsPatch(both)).toEqual({ llm_api_key: '' })
  })

  it('clears narrator params with null when emptied', () => {
    const state = input({ baselineVoiceParams: '{"speed":1}', voiceParamsText: '' })
    expect(buildSettingsPatch(state)).toEqual({ narrator_voice_params: null })
  })
})

describe('settings validation', () => {
  it('accepts unchanged invalid-looking values and catches edited ones', () => {
    const untouched = input()
    untouched.baseline.default_speed = '0.1'
    untouched.form.default_speed = '0.1'
    expect(validateSettings(untouched)).toBeNull()

    const badSpeed = input()
    badSpeed.form.default_speed = '4'
    expect(validateSettings(badSpeed)).toContain('0.25')

    const badInteger = input()
    badInteger.form.budget_tokens = '12000.5'
    expect(validateSettings(badInteger)).toContain('整数')

    const empty = input()
    empty.form.budget_tokens = ''
    expect(validateSettings(empty)).toContain('不能为空')

    const badConfidence = input()
    badConfidence.form.confidence_threshold = '1.5'
    expect(validateSettings(badConfidence)).toContain('置信度')
  })

  it('rejects non-object narrator params JSON', () => {
    const arrayJson = input({ voiceParamsText: '[1,2]' })
    expect(validateSettings(arrayJson)).toContain('JSON 对象')
    const broken = input({ voiceParamsText: '{oops' })
    expect(validateSettings(broken)).toContain('不是合法 JSON')
    const ok = input({ voiceParamsText: '{"speed": 0.9}' })
    expect(validateSettings(ok)).toBeNull()
  })
})
