import { describe, expect, it } from 'vitest'
import {
  PURCHASE_ERROR_CODES,
  PurchaseErrorSchema,
  PurchaseOrderActionSchema,
  PurchaseOrderCreateSchema,
  PurchaseOrderLineInputSchema,
  PurchaseOrderListSchema,
  PurchaseOrderPatchSchema,
  PurchaseOrderRejectSchema,
  PurchaseOrderSchema,
  PurchaseProcessMissingDetailsSchema,
  PurchaseReceiveSchema,
  PurchaseSettingsPatchSchema,
  PurchaseSettingsPresetListSchema,
  PurchaseSettingsSchema,
} from '../index'

const LINE = {
  id: 3, product: { id: 9, name: 'Paper' }, description: 'Paper A4', quantity: 10, unit: 'Units', unit_price: 12.5, subtotal: 125,
  received_quantity: 4, billed_quantity: 0,
}
const ACTIONS = { edit: false, submit_approval: false, withdraw_approval: false, approve: false, reject: false, confirm: false, cancel: true, receive: true }
const APPROVAL = { required: false, state: null, request_id: null, last_decision: null }
const ITEM = {
  id: 7, number: 'P00007', state: 'confirmed', vendor: { id: 5, name: 'Acme Supplies' }, currency: { id: 2, name: 'SAR', symbol: 'ر.س' },
  order_date: '2026-12-01T08:00:00Z', expected_date: '2026-12-10', vendor_reference: 'INV-1', amount_untaxed: 125, amount_total: 125,
  receipt_status: 'partial', billing_status: 'none',
}
const ORDER = {
  ...ITEM, note: '', lines: [LINE], receipts: [{ id: 4, name: 'WH/IN/00004', state: 'received', received_at: '2026-12-03T09:00:00Z' }],
  approval: APPROVAL, actions: ACTIONS, revision: 3,
}
const SETTINGS = {
  order_approval: 'above_threshold', order_threshold: 5000, currency: { id: 2, name: 'SAR', symbol: 'ر.س' },
  receipt_mode: 'manual', receipt_mode_effective: 'manual', approval: { process: { id: 3, name: 'Purchase approval' }, ready: true, blocked_companies: [] },
  revision: 2, can_manage: true,
}

describe('PurchaseOrderSchema', () => {
  it('accepts the serializer fields and refuses any other', () => {
    expect(PurchaseOrderSchema.parse(ORDER)).toEqual(ORDER)
    expect(Object.keys(PurchaseOrderSchema.shape).sort()).toEqual([
      'actions', 'amount_total', 'amount_untaxed', 'approval', 'billing_status', 'currency', 'expected_date', 'id', 'lines', 'note', 'number',
      'order_date', 'receipt_status', 'receipts', 'revision', 'state', 'vendor', 'vendor_reference',
    ])
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, amount_tax: 0 })).toThrow()
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, revision: undefined })).toThrow()
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, lines: [{ ...LINE, tax_ids: [] }] })).toThrow()
  })

  it('takes exactly the five states and the receipt and billing statuses', () => {
    for (const state of ['draft', 'pending_approval', 'approved', 'confirmed', 'cancelled']) expect(PurchaseOrderSchema.parse({ ...ORDER, state }).state).toBe(state)
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, state: 'purchase' })).toThrow()
    for (const receipt_status of ['none', 'pending', 'partial', 'full']) expect(PurchaseOrderSchema.parse({ ...ORDER, receipt_status }).receipt_status).toBe(receipt_status)
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, receipt_status: 'done' })).toThrow()
    for (const billing_status of ['none', 'to_bill', 'billed']) expect(PurchaseOrderSchema.parse({ ...ORDER, billing_status }).billing_status).toBe(billing_status)
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, billing_status: 'invoiced' })).toThrow()
  })

  it('requires every action flag and carries the last approval decision', () => {
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, actions: { ...ACTIONS, receive: undefined } })).toThrow()
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, actions: { ...ACTIONS, print: true } })).toThrow()
    const approval = {
      required: true, state: 'rejected', request_id: 8,
      last_decision: { decision: 'rejected', comment: 'Too expensive', decided_by: { id: 2, name: 'Maha', user_id: 2 }, decided_at: '2026-12-02T10:00:00Z' },
    }
    expect(PurchaseOrderSchema.parse({ ...ORDER, state: 'draft', approval }).approval).toEqual(approval)
    expect(() => PurchaseOrderSchema.parse({ ...ORDER, approval: { ...approval, state: 'sent' } })).toThrow()
  })
})

describe('PurchaseOrderListSchema', () => {
  it('wraps list items (no lines) in {items, total}', () => {
    expect(PurchaseOrderListSchema.parse({ items: [ITEM], total: 1 })).toEqual({ items: [ITEM], total: 1 })
    expect(() => PurchaseOrderListSchema.parse({ items: [ORDER], total: 1 })).toThrow()
    expect(() => PurchaseOrderListSchema.parse({ items: [ITEM], total: 1, next: 2 })).toThrow()
    expect(() => PurchaseOrderListSchema.parse({ items: [ITEM], total: -1 })).toThrow()
  })
})

describe('order writes', () => {
  it('create needs a vendor and never takes a tax, a discount or a price from a non-product line', () => {
    const body = { vendor_id: 5, lines: [{ product_id: 9, quantity: 2 }, { product_id: 9, quantity: 1, unit_price: 0, description: 'x' }] }
    expect(PurchaseOrderCreateSchema.parse(body)).toEqual(body)
    expect(() => PurchaseOrderCreateSchema.parse({})).toThrow()
    expect(() => PurchaseOrderCreateSchema.parse({ ...body, state: 'confirmed' })).toThrow()
    expect(() => PurchaseOrderLineInputSchema.parse({ product_id: 9, quantity: 1, tax_ids: [1] })).toThrow()
    expect(() => PurchaseOrderLineInputSchema.parse({ product_id: 9, quantity: 1, discount_percent: 5 })).toThrow()
  })

  it('bounds a line quantity and price', () => {
    expect(() => PurchaseOrderLineInputSchema.parse({ product_id: 9, quantity: 0 })).toThrow()
    expect(() => PurchaseOrderLineInputSchema.parse({ product_id: 9, quantity: 1_000_001 })).toThrow()
    expect(() => PurchaseOrderLineInputSchema.parse({ product_id: 9, quantity: 1, unit_price: -1 })).toThrow()
    expect(() => PurchaseOrderLineInputSchema.parse({ quantity: 1 })).toThrow()
  })

  it('patch carries the revision and at least one change', () => {
    expect(PurchaseOrderPatchSchema.parse({ note: 'x', expected_date: null, revision: 1 })).toEqual({ note: 'x', expected_date: null, revision: 1 })
    expect(() => PurchaseOrderPatchSchema.parse({ revision: 1 })).toThrow()
    expect(() => PurchaseOrderPatchSchema.parse({ note: 'x' })).toThrow()
    expect(() => PurchaseOrderPatchSchema.parse({ expected_date: '10/12/2026', revision: 1 })).toThrow()
  })

  it('action and reject bodies carry the revision, a rejection also its comment', () => {
    expect(PurchaseOrderActionSchema.parse({ revision: 2 })).toEqual({ revision: 2 })
    expect(() => PurchaseOrderActionSchema.parse({})).toThrow()
    expect(PurchaseOrderRejectSchema.parse({ revision: 2, comment: 'No' })).toEqual({ revision: 2, comment: 'No' })
    expect(() => PurchaseOrderRejectSchema.parse({ revision: 2 })).toThrow()
    expect(() => PurchaseOrderRejectSchema.parse({ revision: 2, comment: '   ' })).toThrow()
  })

  it('receive needs lines with a positive quantity, each line once, and the revision', () => {
    const body = { lines: [{ line_id: 3, quantity: 2 }, { line_id: 4, quantity: 0.5 }], revision: 3 }
    expect(PurchaseReceiveSchema.parse(body)).toEqual(body)
    expect(() => PurchaseReceiveSchema.parse({ ...body, lines: [] })).toThrow()
    expect(() => PurchaseReceiveSchema.parse({ ...body, lines: [{ line_id: 3, quantity: 0 }] })).toThrow()
    expect(() => PurchaseReceiveSchema.parse({ ...body, lines: [{ line_id: 3, quantity: 1 }, { line_id: 3, quantity: 1 }] })).toThrow()
    expect(() => PurchaseReceiveSchema.parse({ lines: body.lines })).toThrow()
  })
})

describe('PurchaseErrorSchema', () => {
  it('lists the error codes of the routes and refuses an unknown one', () => {
    for (const code of PURCHASE_ERROR_CODES) expect(PurchaseErrorSchema.parse({ code, message: 'm' }).code).toBe(code)
    expect(PURCHASE_ERROR_CODES).toEqual(expect.arrayContaining([
      'approval_required', 'approval_stale', 'approval_frozen', 'approval_process_missing', 'approval_branches_unverified', 'process_in_use', 'invalid_state', 'over_receipt',
      'already_received', 'has_bills', 'product_not_purchasable', 'vendor_unavailable', 'pdf_unavailable',
    ]))
    expect(() => PurchaseErrorSchema.parse({ code: 'nope', message: 'm' })).toThrow()
    expect(PurchaseErrorSchema.parse({ code: 'invalid', message: 'm', field: 'lines' }).field).toBe('lines')
  })
})

describe('PurchaseSettingsSchema', () => {
  it('accepts the serializer fields and refuses any other', () => {
    expect(PurchaseSettingsSchema.parse(SETTINGS)).toEqual(SETTINGS)
    expect(PurchaseSettingsSchema.parse({ ...SETTINGS, order_approval: 'off', approval: { process: null, ready: false, blocked_companies: null } }).approval.ready).toBe(false)
    expect(() => PurchaseSettingsSchema.parse({ ...SETTINGS, order_approval: 'sometimes' })).toThrow()
    expect(() => PurchaseSettingsSchema.parse({ ...SETTINGS, order_threshold: -1 })).toThrow()
    expect(() => PurchaseSettingsSchema.parse({ ...SETTINGS, receipt_mode_effective: 'stock' })).toThrow()
    expect(() => PurchaseSettingsSchema.parse({ ...SETTINGS, can_manage: undefined })).toThrow()
    expect(() => PurchaseSettingsSchema.parse({ ...SETTINGS, match_mode: 'two_way' })).toThrow()
  })

  it('names the companies that block approval and why, or null for a caller who does not manage them all', () => {
    const read = (blocked_companies: unknown) => PurchaseSettingsSchema.parse({ ...SETTINGS, approval: { ...SETTINGS.approval, blocked_companies } }).approval.blocked_companies
    const blocked = [{ id: 4, name: 'Jeddah', reason: 'no_process' }, { id: 5, name: 'Dammam', reason: 'no_approver' }]
    expect(read(blocked)).toEqual(blocked)
    expect(read(null)).toBeNull()
    expect(() => read(undefined)).toThrow()
    expect(() => read([{ id: 4, name: 'Jeddah', reason: 'archived' }])).toThrow()
    expect(() => read([{ id: 4, name: 'Jeddah' }])).toThrow()
    expect(PurchaseProcessMissingDetailsSchema.parse({ companies: [{ id: 4, name: 'Jeddah' }] }).companies[0]?.name).toBe('Jeddah')
    expect(() => PurchaseProcessMissingDetailsSchema.parse({ companies: [] })).toThrow()
  })

  it('patch cannot write the effective mode, needs the revision and one change', () => {
    expect(PurchaseSettingsPatchSchema.parse({ order_threshold: 0, revision: 2 })).toEqual({ order_threshold: 0, revision: 2 })
    expect(() => PurchaseSettingsPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => PurchaseSettingsPatchSchema.parse({ order_approval: 'always' })).toThrow()
    expect(() => PurchaseSettingsPatchSchema.parse({ receipt_mode_effective: 'manual', revision: 2 })).toThrow()
    expect(() => PurchaseSettingsPatchSchema.parse({ order_threshold: -5, revision: 2 })).toThrow()
    expect(() => PurchaseSettingsPatchSchema.parse({ receipt_mode: 'stock', revision: 2 })).toThrow()
  })
})

describe('PurchaseSettingsPresetListSchema', () => {
  it('lists presets that never write the approval policy', () => {
    const preset = { key: 'trading', values: { receipt_mode: 'manual' }, matches: true }
    expect(PurchaseSettingsPresetListSchema.parse({ items: [preset], total: 1 }).items[0]).toEqual(preset)
    expect(PurchaseSettingsPresetListSchema.parse({ items: [], total: 0 })).toEqual({ items: [], total: 0 })
    expect(() => PurchaseSettingsPresetListSchema.parse({ items: [{ ...preset, values: { order_approval: 'always' } }], total: 1 })).toThrow()
    expect(() => PurchaseSettingsPresetListSchema.parse({ items: [{ ...preset, key: 'retail' }], total: 1 })).toThrow()
  })
})
