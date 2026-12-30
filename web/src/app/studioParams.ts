// Studio 参数/展示辅助（纯函数，便于测试）：
// - fullParams 把服务端/草稿里的可选字段补齐为可直接绑定的完整形状；
// - 边界常量与检查器控件保持一致（提交前裁剪/校验，服务端仍做最终校验）。
import type { StudioInlineTag, StudioLine, StudioLineParams } from '../api/types'

export type StudioRateMode = 'atempo' | 'instruction'

export interface FullStudioParams {
  emotion: { tags: string[]; intensity: number; text: string }
  pitchSt: number
  rate: number
  rateMode: StudioRateMode
  volumeDb: number
  pauseBeforeMs: number
  pauseAfterMs: number
  inlineTags: StudioInlineTag[]
}

export const STUDIO_TAG_MAX = 3
// P0 听测（2026-12-30）：±4 起不可接受，UI 范围缩至 ±2；服务端仍允许 ±12。
export const STUDIO_PITCH_UI_MIN = -2
export const STUDIO_PITCH_UI_MAX = 2
export const STUDIO_PITCH_STEP = 0.25
export const STUDIO_RATE_MIN = 0.5
export const STUDIO_RATE_MAX = 2
export const STUDIO_VOLUME_MIN = -12
export const STUDIO_VOLUME_MAX = 6
export const STUDIO_PAUSE_MAX_MS = 3000
export const STUDIO_INLINE_TAG_MAX = 20

export const STUDIO_RATE_MODE_OPTIONS: Array<{ value: StudioRateMode; label: string }> = [
  { value: 'atempo', label: '本地 atempo（时长精确，默认）' },
  { value: 'instruction', label: 'MiMo 指令（更自然，时长有误差）' },
]

export const PRESET_VOICES: Array<{ id: string; label: string }> = [
  { id: '冰糖', label: '冰糖（中文女声）' },
  { id: '茉莉', label: '茉莉（中文女声）' },
  { id: '苏打', label: '苏打（中文男声）' },
  { id: '白桦', label: '白桦（中文男声）' },
  { id: 'Chloe', label: 'Chloe（英文女声）' },
  { id: 'Mia', label: 'Mia（英文女声）' },
  { id: 'Milo', label: 'Milo（英文男声）' },
  { id: 'Dean', label: 'Dean（英文男声）' },
]

export const QUICK_INLINE_TAGS: string[] = [
  '（叹气）',
  '（轻笑）',
  '（苦笑）',
  '（语速加快）',
  '（沉默片刻）',
  '（小声）',
  '（提高音量）',
  '（哽咽）',
]

export function fullParams(params?: StudioLineParams | null): FullStudioParams {
  return {
    emotion: {
      tags: [...(params?.emotion?.tags ?? [])],
      intensity: params?.emotion?.intensity ?? 1,
      text: params?.emotion?.text ?? '',
    },
    pitchSt: params?.pitchSt ?? 0,
    rate: params?.rate ?? 1,
    rateMode: params?.rateMode ?? 'atempo',
    volumeDb: params?.volumeDb ?? 0,
    pauseBeforeMs: params?.pauseBeforeMs ?? 0,
    pauseAfterMs: params?.pauseAfterMs ?? 0,
    inlineTags: (params?.inlineTags ?? []).map((item) => ({ ...item })),
  }
}

export function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min
  return Math.min(max, Math.max(min, value))
}

/** 情绪标签开关：最多 3 个；已选中的点一下取消，未选中的在未满时追加。 */
export function toggleEmotionTag(params: FullStudioParams, tag: string): FullStudioParams {
  const tags = params.emotion.tags.includes(tag)
    ? params.emotion.tags.filter((item) => item !== tag)
    : params.emotion.tags.length >= STUDIO_TAG_MAX
      ? params.emotion.tags
      : [...params.emotion.tags, tag]
  return { ...params, emotion: { ...params.emotion, tags } }
}

/** 插入行内标签：位置裁剪到 [0, 文本长度]，同位置按加入顺序追加并排序。 */
export function addInlineTag(
  params: FullStudioParams,
  textLength: number,
  at: number,
  tag: string,
): FullStudioParams {
  const clean = tag.trim()
  if (!clean || params.inlineTags.length >= STUDIO_INLINE_TAG_MAX) return params
  const position = Math.round(clampNumber(at, 0, Math.max(0, textLength)))
  const inlineTags = [...params.inlineTags, { at: position, tag: clean }]
    .sort((a, b) => a.at - b.at)
  return { ...params, inlineTags }
}

export function removeInlineTag(params: FullStudioParams, index: number): FullStudioParams {
  return { ...params, inlineTags: params.inlineTags.filter((_item, idx) => idx !== index) }
}

export function statusLabel(status: StudioLine['status']): string {
  switch (status) {
    case 'ok':
      return '已生成'
    case 'stale':
      return '需重新生成'
    case 'failed':
      return '生成失败'
    default:
      return '待生成'
  }
}

export function formatDuration(ms: number): string {
  if (!ms || ms <= 0) return '—'
  return `${(ms / 1000).toFixed(1)}s`
}

export function formatClock(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

export function describeRoleVoice(role: {
  voiceMode: string
  voiceId: string
  voiceDescription: string
}): string {
  if (role.voiceMode === 'voicedesign') {
    return `设计：${role.voiceDescription || '未填描述'}`
  }
  if (role.voiceMode === 'voiceclone') {
    return `克隆：${role.voiceId || '未选样本'}`
  }
  return `预置：${role.voiceId || '未选音色'}`
}
