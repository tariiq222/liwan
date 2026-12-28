import { describe, expect, it } from 'vitest'
import {
  SalesDeliveredProductsDetailsSchema,
  SalesOpenDeliveriesDetailsSchema,
  SalesDeliveryErrorCodeSchema,
  SalesDeliveryModeSchema,
  SalesDeliveryStatusSchema,
  SalesGoodsInvoicePolicySchema,
  SalesOrderDeliverySchema,
  SalesOrderListSchema,
  SalesOrderSchema,
  SalesSettingsPatchSchema,
  SalesSettingsPresetSchema,
  SalesSettingsSchema,
} from '../../index'

const SETTINGS = {
  visibility: 'own', validity_days: 30, discount_limit_percent: 0, default_terms: '', customer_answer: 'accept', acceptance_confirms: false,
  answered_resend: 'allow', signature_methods: 'draw_or_type', revision: 1, can_manage: true,
}
const CURRENCY = { id: 2, name: 'SAR', symbol: 'ر.س' }
const ORDER = {
  id: 1, number: 'S00001', state: 'confirmed', locked: false, expired: false, source: 'staff', customer_answer: null, customer: { id: 2, name: 'مؤسسة النخيل' },
  salesperson: { id: 2, name: 'Admin', user_id: 2 }, validity_date: null, date: '2026-11-14T08:00:00Z', terms: '', currency: CURRENCY,
  amount_untaxed: 0, amount_tax: 0, amount_total: 0, lines: [],
  actions: { edit: false, confirm: false, cancel: true, reopen: false, lock: true, unlock: false, duplicate: true, assign: false, send: false },
  resend_refused: false,
  support_refused: false,
}
const DELIVERY = {
  status: 'partial',
  lines: [{ line_id: 7, product: { id: 3, name: 'زيت' }, ordered: 10, delivered: 4 }],
  pickings: [{ id: 11, name: 'WH/OUT/00001', state: 'assigned' }],
  can_deliver: false,
}

describe('the delivery settings', () => {
  it('are absent without Inventory, two choices with it, and written with the revision', () => {
    expect(SalesSettingsSchema.parse(SETTINGS).delivery_mode).toBeUndefined()
    const withBridge = { ...SETTINGS, delivery_mode: 'picking', goods_invoice_policy_default: 'delivered', can_manage_delivery: true }
    expect(SalesSettingsSchema.parse(withBridge)).toEqual(withBridge)
    expect(SalesDeliveryModeSchema.options).toEqual(['none', 'picking'])
    expect(SalesGoodsInvoicePolicySchema.options).toEqual(['ordered', 'delivered'])
    const patch = { revision: 2, delivery_mode: 'none', goods_invoice_policy_default: 'ordered' }
    expect(SalesSettingsPatchSchema.parse(patch)).toEqual(patch)
    for (const bad of [{ delivery_mode: 'ship' }, { delivery_mode: true }, { goods_invoice_policy_default: 'order' }, { goods_invoice_policy_default: null }]) {
      expect(() => SalesSettingsSchema.parse({ ...SETTINGS, ...bad })).toThrow()
      expect(() => SalesSettingsPatchSchema.parse({ revision: 2, ...bad })).toThrow()
    }
  })

  it('count as a change in a patch and ride in the preset values, with the fourth sector', () => {
    expect(() => SalesSettingsPatchSchema.parse({ revision: 2 })).toThrow()
    const values = { visibility: 'all', validity_days: 14, discount_limit_percent: 5, customer_answer: 'accept', acceptance_confirms: true, answered_resend: 'allow', signature_methods: 'draw', delivery_mode: 'picking', goods_invoice_policy_default: 'delivered' }
    const preset = { key: 'import_distribution', values, matches: false }
    expect(SalesSettingsPresetSchema.parse(preset)).toEqual(preset)
    expect(() => SalesSettingsPresetSchema.parse({ ...preset, values: { ...values, delivery_mode: 'ship' } })).toThrow()
  })
})

describe('the delivery of an order', () => {
  it('is absent without the bridge, null while nothing is delivered and strict when present', () => {
    expect(SalesOrderSchema.parse(ORDER).delivery).toBeUndefined()
    expect(SalesOrderSchema.parse({ ...ORDER, delivery: null }).delivery).toBeNull()
    expect(SalesOrderSchema.parse({ ...ORDER, delivery: DELIVERY }).delivery).toEqual(DELIVERY)
    expect(SalesOrderDeliverySchema.parse({ ...DELIVERY, pickings: null }).pickings).toBeNull()
    for (const bad of [
      { status: 'shipped' }, { can_deliver: 1 }, { carrier: 'x' }, { pickings: [{ id: 11, name: 'WH/OUT/00001', state: 'sent' }] },
      { pickings: [{ id: 11, name: '', state: 'done' }] }, { lines: [{ line_id: 7, product: { id: 3, name: 'x' }, ordered: 1 }] },
      { lines: [{ line_id: 0, product: { id: 3, name: 'x' }, ordered: 1, delivered: 0 }] },
    ]) {
      expect(() => SalesOrderDeliverySchema.parse({ ...DELIVERY, ...bad })).toThrow()
    }
    const { pickings: _pickings, ...short } = DELIVERY
    expect(() => SalesOrderDeliverySchema.parse(short)).toThrow()
  })

  it('names exactly the statuses and error codes the server answers', () => {
    expect(SalesDeliveryStatusSchema.options).toEqual(['none', 'to_create', 'waiting', 'partial', 'delivered'])
    expect(SalesDeliveryErrorCodeSchema.options).toEqual([
      'open_deliveries', 'delivered_products_exist', 'delivery_off', 'policy_in_use', 'order_not_confirmed', 'order_locked', 'nothing_to_deliver',
    ])
  })

  it('does not change the list row', () => {
    const { lines: _lines, actions: _actions, resend_refused: _refused, support_refused: _support, ...row } = ORDER
    expect(SalesOrderListSchema.parse({ items: [row], total: 1 }).items).toHaveLength(1)
    expect(() => SalesOrderListSchema.parse({ items: [{ ...row, delivery: DELIVERY }], total: 1 })).toThrow()
  })
})

describe('what keeps the delivery mode on', () => {
  it('lists the first open delivery moves and counts the hidden ones', () => {
    const details = { items: [{ picking: { id: 11, name: 'WH/OUT/00001' }, product: { id: 5, name: 'Oil' } }], hidden: 3 }
    expect(SalesOpenDeliveriesDetailsSchema.parse(details)).toEqual(details)
    expect(() => SalesOpenDeliveriesDetailsSchema.parse({ items: [], hidden: -1 })).toThrow()
    expect(() => SalesOpenDeliveriesDetailsSchema.parse({ items: [] })).toThrow()
    expect(() => SalesOpenDeliveriesDetailsSchema.parse({ items: [{ id: 11, name: 'WH/OUT/00001' }], hidden: 0 })).toThrow()
  })

  it('counts the goods products invoiced on delivery', () => {
    expect(SalesDeliveredProductsDetailsSchema.parse({ count: 2 })).toEqual({ count: 2 })
    expect(() => SalesDeliveredProductsDetailsSchema.parse({ count: 0 })).toThrow()
    expect(() => SalesDeliveredProductsDetailsSchema.parse({ items: [], hidden: 0 })).toThrow()
  })
})
