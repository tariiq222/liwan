import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PurchaseOrderCreateSchema, PurchaseOrderPatchSchema, PurchaseOrderSchema } from '@liwan/contracts'
import { emptyPurchaseDraft, hasPurchaseDraftErrors, purchaseCreateBody, purchaseDraftFromOrder, purchaseLineAmount, purchaseLineWithProduct, purchasePatchBody, validatePurchaseDraft } from '../purchaseOrderDraft'

const fixture = (name: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../../packages/contracts/fixtures/purchase', `${name}.json`), 'utf8'))
const saved = PurchaseOrderSchema.parse({ ...fixture('order-detail'), lines: [fixture('order-detail').lines[0]], state: 'draft', revision: 4 })

describe('the purchase order draft', () => {
  it('starts with one empty line and asks for a vendor and a product', () => {
    const errors = validatePurchaseDraft(emptyPurchaseDraft())
    expect(errors).toMatchObject({ vendor: true, noLines: false, lines: [{ product: true }] })
    expect(hasPurchaseDraftErrors(errors)).toBe(true)
  })

  it('checks quantity and a typed price, and lets the price stay blank', () => {
    const draft = emptyPurchaseDraft()
    draft.vendorId = 3
    draft.lines = [{ ...draft.lines[0]!, productId: 2, quantity: '0' }, { ...draft.lines[0]!, key: 99, productId: 2, quantity: '2', priceUnit: '-1' }, { ...draft.lines[0]!, key: 100, productId: 2, quantity: '2.5', priceUnit: '' }]
    expect(validatePurchaseDraft(draft).lines).toEqual([{ quantity: true }, { priceUnit: true }, {}])
  })

  it('builds a create body the contract accepts, without a blank date, reference, note or price', () => {
    const draft = emptyPurchaseDraft()
    draft.vendorId = 3
    draft.lines = [{ ...draft.lines[0]!, productId: 2, quantity: '4' }]
    const body = purchaseCreateBody(draft)
    expect(body).toEqual({ vendor_id: 3, lines: [{ product_id: 2, quantity: 4 }] })
    expect(PurchaseOrderCreateSchema.parse(body)).toEqual(body)
    expect(purchaseCreateBody({ ...draft, expectedDate: '2026-12-20', vendorReference: ' R-1 ', note: ' x ', lines: [{ ...draft.lines[0]!, productId: 2, quantity: '1', priceUnit: '9.5' }] }))
      .toEqual({ vendor_id: 3, expected_date: '2026-12-20', vendor_reference: 'R-1', note: 'x', lines: [{ product_id: 2, quantity: 1, unit_price: 9.5 }] })
  })

  it('reads a saved order back and patches it with the revision that was read', () => {
    const draft = purchaseDraftFromOrder(saved)
    const line = saved.lines[0]!
    expect(draft).toMatchObject({ vendorId: saved.vendor.id, vendorName: saved.vendor.name, expectedDate: saved.expected_date, vendorReference: saved.vendor_reference ?? '' })
    expect(draft.lines[0]).toMatchObject({ id: line.id, productId: line.product.id, quantity: String(line.quantity), priceUnit: String(line.unit_price) })
    const patch = purchasePatchBody(saved, { ...draft, vendorReference: '  ', expectedDate: null })
    expect(patch).toEqual({ vendor_id: saved.vendor.id, expected_date: null, vendor_reference: null, note: '', lines: [{ id: line.id, product_id: line.product.id, quantity: line.quantity, unit_price: line.unit_price }], revision: saved.revision })
    expect(PurchaseOrderPatchSchema.parse(patch)).toEqual(patch)
  })

  it('treats a changed product as a new line priced by the server', () => {
    const line = purchaseDraftFromOrder(saved).lines[0]!
    expect(purchaseLineWithProduct(line, { id: 8, name: 'Pens', unit_price: 99, currency: { name: 'SAR' } })).toMatchObject({ id: null, productId: 8, productName: 'Pens', priceUnit: '' })
  })

  it('previews an amount only once the price is typed', () => {
    expect(purchaseLineAmount({ quantity: '3', priceUnit: '' })).toBeNull()
    expect(purchaseLineAmount({ quantity: '3', priceUnit: '2.5' })).toBe(7.5)
  })
})
