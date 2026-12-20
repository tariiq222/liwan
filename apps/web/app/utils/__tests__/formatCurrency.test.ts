import { describe, expect, it } from 'vitest'
import { currencyLabel, formatCurrency } from '../formatCurrency'

describe('formatCurrency', () => {
  it('standardizes SAR to <amount> SAR in English and <amount> ر.س (no trailing dot) in Arabic', () => {
    expect(formatCurrency(115, 'SAR', 'en')).toBe('115.00 SAR')
    expect(formatCurrency(1234.5, 'SAR', 'ar')).toBe('1,234.50 ر.س')
    expect(formatCurrency(874, 'SAR', 'ar')).toBe('874.00 ر.س')
    expect(formatCurrency(-18000, 'SAR', 'ar')).toBe('-18,000.00 ر.س')
    expect(formatCurrency(1234.5, 'SAR', 'ar')).not.toMatch(/[\u0660-\u0669]/)
  })

  it('normalizes currency labels for SAR per locale and passes other codes through', () => {
    expect(currencyLabel('SAR', 'ar')).toBe('ر.س')
    expect(currencyLabel('SAR', 'en')).toBe('SAR')
    expect(currencyLabel('USD', 'ar')).toBe('USD')
  })

  it('survives an unknown currency code', () => {
    expect(formatCurrency(5, 'ZZ', 'en')).toBe('5 ZZ')
  })
})
