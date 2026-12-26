import { describe, expect, it } from 'vitest'
import { formatBytes, formatDate, jsonText, shortId, stateClass, statusClass, truncate } from './format'

describe('formatDate', () => {
  it('renders an em dash for missing values', () => {
    expect(formatDate(undefined)).toBe('—')
    expect(formatDate(null)).toBe('—')
    expect(formatDate('')).toBe('—')
  })

  it('returns the original string for unparseable input', () => {
    expect(formatDate('not-a-date')).toBe('not-a-date')
  })

  it('appends Z to naive ISO timestamps so they parse as UTC', () => {
    const formatted = formatDate('2026-01-02T03:04:05')
    expect(formatted).not.toBe('2026-01-02T03:04:05')
    expect(formatted).toMatch(/\d/)
  })

  it('passes through timestamps that already carry a zone', () => {
    const input = '2026-01-02T03:04:05Z'
    const formatted = formatDate(input)
    expect(formatted).not.toBe(input)
    expect(formatted).toMatch(/\d/)
  })
})

describe('formatBytes', () => {
  it('handles missing and invalid values', () => {
    expect(formatBytes(undefined)).toBe('—')
    expect(formatBytes(null)).toBe('—')
    expect(formatBytes(Number.NaN)).toBe('—')
  })

  it('formats bytes and larger units', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(10 * 1024)).toBe('10 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })

  it('clamps negative values to zero', () => {
    expect(formatBytes(-5)).toBe('0 B')
  })
})

describe('shortId', () => {
  it('returns an em dash when missing', () => {
    expect(shortId(undefined)).toBe('—')
    expect(shortId('')).toBe('—')
  })

  it('truncates long identifiers and keeps short ones', () => {
    expect(shortId('0123456789abcdef')).toBe('01234567')
    expect(shortId('abc')).toBe('abc')
    expect(shortId('0123456789abcdef', 4)).toBe('0123')
  })
})

describe('truncate', () => {
  it('keeps short text unchanged', () => {
    expect(truncate('hello')).toBe('hello')
  })

  it('cuts long text and appends an ellipsis', () => {
    const out = truncate('x'.repeat(200), 10)
    expect(out).toHaveLength(10)
    expect(out.endsWith('…')).toBe(true)
  })

  it('stringifies non-string input', () => {
    expect(truncate(42)).toBe('42')
    expect(truncate(null)).toBe('')
  })
})

describe('jsonText', () => {
  it('pretty-prints objects', () => {
    expect(jsonText({ a: 1 })).toBe('{\n  "a": 1\n}')
  })

  it('falls back to String() for circular input', () => {
    const circular: Record<string, unknown> = {}
    circular.self = circular
    expect(typeof jsonText(circular)).toBe('string')
  })
})

describe('stateClass', () => {
  it('maps capability states to monochrome badge classes', () => {
    expect(stateClass('IMPLEMENTED AND VERIFIED')).toBe('verified')
    expect(stateClass('IMPLEMENTED BUT UNVERIFIED')).toBe('unverified')
    expect(stateClass('PARTIALLY IMPLEMENTED')).toBe('partial')
    expect(stateClass('BLOCKED ON THIS HOST')).toBe('blocked')
    expect(stateClass('NOT IMPLEMENTED')).toBe('missing')
    expect(stateClass('IMPLEMENTED')).toBe('implemented')
    expect(stateClass('something else')).toBe('neutral')
  })
})

describe('statusClass', () => {
  it('maps lifecycle statuses to monochrome badge classes', () => {
    expect(statusClass('completed')).toBe('verified')
    expect(statusClass('approved')).toBe('verified')
    expect(statusClass('failed')).toBe('blocked')
    expect(statusClass('conflict')).toBe('blocked')
    expect(statusClass('running')).toBe('unverified')
    expect(statusClass('awaiting_approval')).toBe('unverified')
    expect(statusClass('cancelled')).toBe('neutral')
    expect(statusClass('unknown-status')).toBe('neutral')
  })
})
