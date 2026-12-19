import { describe, expect, it } from 'vitest'
import { PURCHASE_ERROR_CODES } from '@liwan/contracts'
import ar from '../../../../i18n/locales/ar/purchase.json'
import en from '../../../../i18n/locales/en/purchase.json'
import { PURCHASE_REFUSAL_CODES, purchaseFieldRef, purchaseFormField, purchaseRefusalKey } from '../purchaseErrors'

describe('purchase refusals', () => {
  it('reads the field a 422 names, a header field or a line field', () => {
    expect(purchaseFieldRef('vendor_id')).toEqual({ kind: 'order', field: 'vendor_id' })
    expect(purchaseFieldRef('lines.2.unit_price')).toEqual({ kind: 'line', index: 2, field: 'unit_price' })
    expect(purchaseFieldRef('lines.2.tax_ids')).toBeNull()
    expect(purchaseFieldRef('x')).toBeNull()
    expect(purchaseFormField({ status: 422, code: 'invalid', field: 'lines.0.quantity' })).toEqual({ kind: 'line', index: 0, field: 'quantity' })
    expect(purchaseFormField({ status: 403, code: 'forbidden', field: 'vendor_id' })).toBeNull()
  })

  it('names a locale key for each refusal it explains and none for the generic ones', () => {
    expect(purchaseRefusalKey({ status: 422, code: 'over_receipt' })).toBe('purchase.errors.over_receipt')
    expect(purchaseRefusalKey({ status: 409, code: 'conflict' })).toBe('purchase.errors.conflict')
    expect(purchaseRefusalKey({ status: 422, code: 'invalid', field: 'note' })).toBeNull()
    expect(purchaseRefusalKey(null)).toBeNull()
  })

  it('has an explanation in both languages for every code, and only codes the contract names', () => {
    for (const code of PURCHASE_REFUSAL_CODES) {
      expect(PURCHASE_ERROR_CODES as readonly string[]).toContain(code)
      expect((ar.purchase.errors as Record<string, string>)[code], `ar ${code}`).toBeTruthy()
      expect((en.purchase.errors as Record<string, string>)[code], `en ${code}`).toBeTruthy()
    }
    expect(Object.keys(ar.purchase.errors).sort()).toEqual([...PURCHASE_REFUSAL_CODES].sort())
    expect(Object.keys(en.purchase.errors).sort()).toEqual([...PURCHASE_REFUSAL_CODES].sort())
  })
})
