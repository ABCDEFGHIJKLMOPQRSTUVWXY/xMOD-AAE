import { describe, expect, it } from 'vitest'
import { activeNavKey, buildHash, parseHash } from './navigation'

describe('parseHash', () => {
  it('maps tabs and reader routes', () => {
    expect(parseHash('#/shelf')).toEqual({ view: 'shelf', bookId: null })
    expect(parseHash('#/tasks')).toEqual({ view: 'tasks', bookId: null })
    expect(parseHash('#/settings')).toEqual({ view: 'settings', bookId: null })
    expect(parseHash('#/studio')).toEqual({ view: 'studio', bookId: null })
    expect(parseHash('#/reader/b1')).toEqual({ view: 'reader', bookId: 'b1' })
  })

  it('falls back to shelf for empty/unknown/malformed input', () => {
    expect(parseHash('')).toEqual({ view: 'shelf', bookId: null })
    expect(parseHash('#/')).toEqual({ view: 'shelf', bookId: null })
    expect(parseHash('#/unknown')).toEqual({ view: 'shelf', bookId: null })
    expect(parseHash('#/reader/')).toEqual({ view: 'shelf', bookId: null })
  })

  it('decodes encoded book ids', () => {
    const hash = buildHash('reader', '书/1 号')
    expect(hash).toBe('#/reader/' + encodeURIComponent('书/1 号'))
    expect(parseHash(hash)).toEqual({ view: 'reader', bookId: '书/1 号' })
  })
})

describe('buildHash / activeNavKey', () => {
  it('omits reader without a book', () => {
    expect(buildHash('reader', null)).toBe('#/shelf')
    expect(buildHash('shelf')).toBe('#/shelf')
    expect(buildHash('tasks')).toBe('#/tasks')
    expect(buildHash('studio')).toBe('#/studio')
  })

  it('marks shelf active while reading (back semantics)', () => {
    expect(activeNavKey('reader')).toBe('shelf')
    expect(activeNavKey('tasks')).toBe('tasks')
    expect(activeNavKey('settings')).toBe('settings')
    expect(activeNavKey('studio')).toBe('studio')
    expect(activeNavKey('shelf')).toBe('shelf')
  })
})
