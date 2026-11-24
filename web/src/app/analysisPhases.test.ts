import { describe, expect, it } from 'vitest'
import {
  bookAnalysisLabel,
  bookAnalysisTone,
  describePhase,
  isActivePhase,
  isTerminalPhase,
  progressPercent,
} from './analysisPhases'

describe('analysis phases', () => {
  it('distinguishes cancelling from cancelled', () => {
    expect(describePhase('cancelling')?.label).toBe('取消中')
    expect(describePhase('cancelled')?.label).toBe('已取消')
    expect(isActivePhase('cancelling')).toBe(true)
    expect(isTerminalPhase('cancelling')).toBe(false)
    expect(isTerminalPhase('cancelled')).toBe(true)
  })

  it('treats partial and interrupted as non-success terminal states', () => {
    expect(describePhase('partial')?.tone).toBe('warning')
    expect(describePhase('interrupted')?.tone).toBe('error')
    expect(describePhase('completed')?.tone).toBe('success')
    expect(isTerminalPhase('partial')).toBe(true)
    expect(isTerminalPhase('interrupted')).toBe(true)
  })

  it('returns null for unknown or missing phases', () => {
    expect(describePhase(null)).toBeNull()
    expect(describePhase('weird')).toBeNull()
  })

  it('computes clamped progress', () => {
    expect(progressPercent(3, 10)).toBe(30)
    expect(progressPercent(0, 0)).toBe(0)
    expect(progressPercent(null, null)).toBe(0)
    expect(progressPercent(20, 10)).toBe(100)
    expect(progressPercent(-5, 10)).toBe(0)
  })
})

describe('book analysis labels', () => {
  it('keeps never-analysed distinct from failures', () => {
    expect(bookAnalysisLabel(null)).toBe('未分析')
    expect(bookAnalysisLabel('failed')).toBe('分析失败')
    expect(bookAnalysisTone(null)).toBe('none')
    expect(bookAnalysisTone('failed')).toBe('error')
    expect(bookAnalysisTone('completed')).toBe('success')
  })
})
