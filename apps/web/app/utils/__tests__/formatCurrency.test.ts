import { describe, expect, it } from 'vitest'
import { formatCurrency } from '../formatCurrency'

describe('formatCurrency', () => {
  it('formats an amount in its currency', () => {
    expect(formatCurrency(115, 'SAR', 'en')).toContain('115')
  })

  it('uses Western 0-9 digits in Arabic instead of Eastern Arabic-Indic digits', () => {
    const formatted = formatCurrency(1234.5, 'SAR', 'ar')
    expect(formatted).toContain('1,234.50')
    expect(formatted).not.toMatch(/[\u0660-\u0669]/)
  })

  it('survives an unknown currency code', () => {
    expect(formatCurrency(5, 'ZZ', 'en')).toBe('5 ZZ')
  })
})
