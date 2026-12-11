// 设置表单的纯逻辑（P4-02）：键集合、默认值、patch 计算与本地校验。
//
// 与契约 §8 对齐：只提交变化过的键；数值键按数字提交；密钥三态
// （留空=保留、填写=设置、勾选清除=提交空串）。放在组件外便于单测。
export const TEXT_KEYS = [
  'llm_mode',
  'llm_endpoint',
  'llm_model',
  'tts_driver',
  'narrator_driver',
  'narrator_voice',
  'ffmpeg_path',
  // P6-01：重分析收敛开关（on/off）。默认开启，关闭后回到「命中块之后全部重跑」。
  'reanalysis_convergence',
] as const

export const NUMBER_KEYS = [
  'default_speed',
  'cache_size_limit_mb',
  'budget_tokens',
  'chunk_target_size',
  'chunk_min_size',
  'chunk_max_size',
  'overlap_size',
  'confidence_threshold',
  'token_per_char',
  'active_character_limit',
] as const

const INTEGER_KEYS = new Set([
  'cache_size_limit_mb',
  'budget_tokens',
  'chunk_target_size',
  'chunk_min_size',
  'chunk_max_size',
  'overlap_size',
  'active_character_limit',
])

export const SECRET_KEYS = ['llm_api_key', 'mimo_api_key'] as const
export type SecretKey = (typeof SECRET_KEYS)[number]

export const SETTINGS_DEFAULTS: Record<string, string> = {
  llm_mode: 'ollama',
  llm_endpoint: '',
  llm_model: '',
  tts_driver: 'edge-tts',
  narrator_driver: '',
  narrator_voice: '',
  ffmpeg_path: '',
  reanalysis_convergence: 'on',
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
}

export interface PatchInput {
  form: Record<string, string>
  baseline: Record<string, string>
  /** 用户本轮在密钥框里输入的值（空串=没填）。 */
  secrets: Record<SecretKey, string>
  /** 用户勾选了「清除已保存密钥」。 */
  clear: Record<SecretKey, boolean>
  voiceParamsText: string
  baselineVoiceParams: string
}

export type SettingsPatch = Record<string, string | number | null>

function text(form: Record<string, string>, key: string): string {
  return String(form[key] ?? '')
}

/** 变化过的键（含密钥三态与音色参数 JSON），用于「N 项待保存」。 */
export function changedSettingKeys(input: PatchInput): string[] {
  const keys: string[] = []
  for (const key of [...TEXT_KEYS, ...NUMBER_KEYS]) {
    if (text(input.form, key) !== text(input.baseline, key)) keys.push(key)
  }
  for (const key of SECRET_KEYS) {
    if (input.clear[key] || input.secrets[key]) keys.push(key)
  }
  if (input.voiceParamsText !== input.baselineVoiceParams) keys.push('narrator_voice_params')
  return keys
}

/** patch 只包含变化的键；数值键转数字，音色参数为空时提交 null（清除）。 */
export function buildSettingsPatch(input: PatchInput): SettingsPatch {
  const patch: SettingsPatch = {}
  for (const key of TEXT_KEYS) {
    if (text(input.form, key) !== text(input.baseline, key)) {
      patch[key] = text(input.form, key)
    }
  }
  for (const key of NUMBER_KEYS) {
    if (text(input.form, key) !== text(input.baseline, key)) {
      patch[key] = Number(text(input.form, key))
    }
  }
  if (input.voiceParamsText !== input.baselineVoiceParams) {
    patch.narrator_voice_params = input.voiceParamsText.trim() || null
  }
  for (const key of SECRET_KEYS) {
    if (input.clear[key]) patch[key] = ''
    else if (input.secrets[key]) patch[key] = input.secrets[key]
  }
  return patch
}

/** 本地校验：只检查本次改动过的键，非法值先拦下，不把明显错误发给服务端。 */
export function validateSettings(input: PatchInput): string | null {
  for (const key of NUMBER_KEYS) {
    if (text(input.form, key) === text(input.baseline, key)) continue
    const raw = text(input.form, key).trim()
    if (!raw) return `${key} 不能为空`
    const value = Number(raw)
    if (!Number.isFinite(value)) return `${key} 必须是数字`
    if (INTEGER_KEYS.has(key) && !Number.isInteger(value)) return `${key} 必须是整数`
  }
  const speedChanged = text(input.form, 'default_speed') !== text(input.baseline, 'default_speed')
  const speed = Number(text(input.form, 'default_speed'))
  if (speedChanged && (speed < 0.25 || speed > 3)) {
    return '默认播放速度需在 0.25–3.0 之间'
  }
  const confidenceChanged =
    text(input.form, 'confidence_threshold') !== text(input.baseline, 'confidence_threshold')
  const confidence = Number(text(input.form, 'confidence_threshold'))
  if (confidenceChanged && (confidence < 0 || confidence > 1)) {
    return '置信度阈值需在 0–1 之间'
  }
  if (input.voiceParamsText.trim() && input.voiceParamsText !== input.baselineVoiceParams) {
    try {
      const parsed: unknown = JSON.parse(input.voiceParamsText)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        return '旁白音色参数必须是 JSON 对象'
      }
    } catch {
      return '旁白音色参数不是合法 JSON'
    }
  }
  return null
}
