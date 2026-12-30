import { describe, expect, it } from 'vitest'
import {
  STUDIO_PITCH_UI_MAX,
  STUDIO_PITCH_UI_MIN,
  addInlineTag,
  describeRoleVoice,
  formatClock,
  formatDuration,
  fullParams,
  removeInlineTag,
  statusLabel,
  toggleEmotionTag,
} from './studioParams'

describe('studioParams helpers', () => {
  it('fullParams fills defaults without mutating input', () => {
    const raw = { emotion: { tags: ['悲伤'] }, pitchSt: 2 }
    const full = fullParams(raw)
    expect(full).toEqual({
      emotion: { tags: ['悲伤'], intensity: 1, text: '' },
      pitchSt: 2,
      rate: 1,
      rateMode: 'atempo',
      volumeDb: 0,
      pauseBeforeMs: 0,
      pauseAfterMs: 0,
      inlineTags: [],
    })
    expect(fullParams(undefined).emotion.tags).toEqual([])
    expect(fullParams({ rateMode: 'instruction' }).rateMode).toBe('instruction')
    full.emotion.tags.push('愤怒')
    expect(raw.emotion.tags).toEqual(['悲伤'])
  })

  it('uses P0 listening pitch UI bounds of ±2', () => {
    expect(fullParams({ pitchSt: 2 }).pitchSt).toBe(2)
    expect(STUDIO_PITCH_UI_MIN).toBe(-2)
    expect(STUDIO_PITCH_UI_MAX).toBe(2)
  })

  it('toggleEmotionTag adds, removes and caps at three tags', () => {
    let params = fullParams()
    params = toggleEmotionTag(params, '悲伤')
    params = toggleEmotionTag(params, '压低')
    expect(params.emotion.tags).toEqual(['悲伤', '压低'])
    params = toggleEmotionTag(params, '悲伤')
    expect(params.emotion.tags).toEqual(['压低'])
    params = toggleEmotionTag(params, '平静')
    params = toggleEmotionTag(params, '冷漠')
    params = toggleEmotionTag(params, '愤怒')
    expect(params.emotion.tags).toEqual(['压低', '平静', '冷漠'])
  })

  it('addInlineTag clamps position, sorts and cleans input', () => {
    let params = fullParams()
    params = addInlineTag(params, 5, 99, '（叹气）')
    params = addInlineTag(params, 5, -3, '（轻笑）')
    params = addInlineTag(params, 5, 0, '   ')
    expect(params.inlineTags).toEqual([
      { at: 0, tag: '（轻笑）' },
      { at: 5, tag: '（叹气）' },
    ])
    params = removeInlineTag(params, 0)
    expect(params.inlineTags).toEqual([{ at: 5, tag: '（叹气）' }])
    for (let i = 0; i < 30; i += 1) params = addInlineTag(params, 5, 0, `t${i}`)
    expect(params.inlineTags.length).toBeLessThanOrEqual(20)
  })

  it('formats labels/durations and role voices', () => {
    expect(statusLabel('ok')).toBe('已生成')
    expect(statusLabel('stale')).toBe('需重新生成')
    expect(statusLabel('failed')).toBe('生成失败')
    expect(statusLabel('pending')).toBe('待生成')
    expect(formatDuration(0)).toBe('—')
    expect(formatDuration(1500)).toBe('1.5s')
    expect(formatClock(65000)).toBe('01:05')
    expect(formatClock(-5)).toBe('00:00')
    expect(
      describeRoleVoice({ voiceMode: 'preset', voiceId: '冰糖', voiceDescription: '' }),
    ).toBe('预置：冰糖')
    expect(
      describeRoleVoice({ voiceMode: 'voicedesign', voiceId: '', voiceDescription: '低沉' }),
    ).toBe('设计：低沉')
    expect(
      describeRoleVoice({ voiceMode: 'voiceclone', voiceId: 's1', voiceDescription: '' }),
    ).toBe('克隆：s1')
  })
})
