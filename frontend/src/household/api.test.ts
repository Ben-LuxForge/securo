import { describe, expect, it } from 'vitest'
import { addMonths, formatPence, parsePence } from '@/household/api'

describe('household money and months', () => {
  it('parses pounds and pence exactly, refusing anything else', () => {
    expect(parsePence('12')).toBe(1200)
    expect(parsePence('12.5')).toBe(1250)
    expect(parsePence('12.05')).toBe(1205)
    expect(parsePence('12.005')).toBeNull()
    expect(parsePence('-3')).toBeNull()
    expect(parsePence('abc')).toBeNull()
  })

  it('formats pence as pounds', () => {
    expect(formatPence(123456)).toBe('£1,234.56')
  })

  it('moves across year ends', () => {
    expect(addMonths('2026-12', 1)).toBe('2027-01')
    expect(addMonths('2027-01', -1)).toBe('2026-12')
  })
})
