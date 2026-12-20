import { describe, expect, it } from 'vitest'
import {
  INVENTORY_LIMITS,
  InventoryAdjustmentCreateSchema,
  InventoryAdjustmentListSchema,
  InventoryLocationArchiveSchema,
  InventoryLocationCreateSchema,
  InventoryLocationListSchema,
  InventoryLocationPatchSchema,
  InventoryMoveListSchema,
  InventoryNegativeStockDetailsSchema,
  InventoryNegativeStockExistsDetailsSchema,
  InventoryPickingCreateSchema,
  InventoryPickingDetailSchema,
  InventoryPickingListSchema,
  InventoryPickingPatchSchema,
  InventoryPickingValidateSchema,
  InventoryProductStockSchema,
  InventoryScrapCreateSchema,
  InventoryScrapListSchema,
  InventorySettingsPatchSchema,
  InventorySettingsPresetListSchema,
  InventorySettingsSchema,
  InventoryStockListSchema,
  InventoryWarehouseListSchema,
} from '../index'

const REF = { id: 3, name: 'Main' }
const list = (item: object) => ({ items: [item], total: 1 })
const rejectsExtraKey = (schema: { parse: (value: unknown) => unknown }, value: object) =>
  expect(() => schema.parse({ ...value, cost: 1 })).toThrow()

const SETTINGS = { negative_stock: 'block', revision: 1, can_manage: true }
const WAREHOUSE = { id: 1, name: 'Main warehouse', code: 'WH', company: REF, stock_location: REF }
const LOCATION = {
  id: 8, name: 'Shelf A', complete_name: 'WH/Stock/Shelf A', usage: 'internal', parent: REF, warehouse: REF, company: REF, active: true,
}
const STOCK_ROW = { product: REF, location: REF, warehouse: REF, unit: 'Units', quantity: -2, reserved: 0, available: -2, negative: true }
const MOVE = {
  id: 4, kind: 'internal', state: 'done', date: '2026-12-18T08:00:00Z', reference: 'WH/INT/00001', picking: REF, product: REF,
  source: REF, destination: REF, quantity: 5, unit: 'Units',
}
const PICKING = {
  id: 6, name: 'WH/INT/00001', kind: 'internal', state: 'assigned', scheduled_date: null, source_location: REF, destination_location: REF,
  warehouse: REF, partner: null, source: null,
}
const PICKING_DETAIL = {
  ...PICKING, note: null, backorder_of: null,
  source: { kind: 'purchase_order', id: 12, name: 'P00012' },
  lines: [{ id: 1, product: REF, unit: 'Units', demand: 5, reserved: 5, done: 0 }],
  actions: { edit: false, confirm: false, reserve: false, validate: true, cancel: true },
}
const ADJUSTMENT = {
  id: 2, date: '2026-12-18T08:00:00Z', reference: null, product: REF, location: REF, unit: null, previous: 4, counted: 6, difference: 2,
}
const SCRAP = { id: 1, name: 'SP/00001', date: '2026-12-18T08:00:00Z', product: REF, location: REF, quantity: 1, unit: null, reason: 'Broken' }

describe('settings', () => {
  it('are strict and carry the policy, the revision and the manage right', () => {
    expect(InventorySettingsSchema.parse(SETTINGS)).toEqual(SETTINGS)
    expect(() => InventorySettingsSchema.parse({ ...SETTINGS, negative_stock: 'warn' })).toThrow()
    rejectsExtraKey(InventorySettingsSchema, SETTINGS)
  })

  it('patch needs the revision and at least one change', () => {
    expect(InventorySettingsPatchSchema.parse({ negative_stock: 'allow', revision: 2 })).toEqual({ negative_stock: 'allow', revision: 2 })
    expect(() => InventorySettingsPatchSchema.parse({ revision: 2 })).toThrow()
    expect(() => InventorySettingsPatchSchema.parse({ negative_stock: 'allow' })).toThrow()
  })

  it('lists presets with the values they write', () => {
    const preset = { key: 'contracting', values: { negative_stock: 'allow' }, matches: false }
    expect(InventorySettingsPresetListSchema.parse(list(preset))).toEqual(list(preset))
    expect(() => InventorySettingsPresetListSchema.parse(list({ ...preset, key: 'retail' }))).toThrow()
  })
})

describe('warehouses and locations', () => {
  it('parse inside the {items, total} envelope and reject extra keys', () => {
    expect(InventoryWarehouseListSchema.parse(list(WAREHOUSE))).toEqual(list(WAREHOUSE))
    expect(InventoryLocationListSchema.parse(list(LOCATION))).toEqual(list(LOCATION))
    expect(() => InventoryLocationListSchema.parse(list({ ...LOCATION, usage: 'bin' }))).toThrow()
    expect(() => InventoryLocationListSchema.parse({ ...list(LOCATION), total: -1 })).toThrow()
    rejectsExtraKey(InventoryWarehouseListSchema.shape.items.element, WAREHOUSE)
  })

  it('create needs a name and a parent; patch needs a change; archive takes no body', () => {
    expect(InventoryLocationCreateSchema.parse({ name: ' Shelf B ', parent_id: 3 }).name).toBe('Shelf B')
    expect(() => InventoryLocationCreateSchema.parse({ name: ' ', parent_id: 3 })).toThrow()
    expect(() => InventoryLocationCreateSchema.parse({ name: 'x'.repeat(INVENTORY_LIMITS.name + 1), parent_id: 3 })).toThrow()
    expect(() => InventoryLocationCreateSchema.parse({ name: 'Shelf', parent_id: 3, usage: 'view' })).toThrow()
    expect(InventoryLocationPatchSchema.parse({ parent_id: 4 })).toEqual({ parent_id: 4 })
    expect(() => InventoryLocationPatchSchema.parse({})).toThrow()
    expect(InventoryLocationArchiveSchema.parse({})).toEqual({})
    expect(() => InventoryLocationArchiveSchema.parse({ active: false })).toThrow()
  })
})

describe('stock', () => {
  it('lists on-hand rows with the negative flag and no cost', () => {
    expect(InventoryStockListSchema.parse(list(STOCK_ROW))).toEqual(list(STOCK_ROW))
    rejectsExtraKey(InventoryStockListSchema.shape.items.element, STOCK_ROW)
    expect(() => InventoryStockListSchema.parse(list({ ...STOCK_ROW, negative: 1 }))).toThrow()
    expect(Object.keys(InventoryStockListSchema.shape.items.element.shape).sort())
      .toEqual(['available', 'location', 'negative', 'product', 'quantity', 'reserved', 'unit', 'warehouse'])
  })

  it('shows one product with its totals and locations', () => {
    const detail = { product: REF, unit: 'Units', quantity: 3, reserved: 1, available: 2, negative: false, locations: [{ location: REF, quantity: 3, reserved: 1, available: 2, negative: false }] }
    expect(InventoryProductStockSchema.parse(detail)).toEqual(detail)
    expect(() => InventoryProductStockSchema.parse({ ...detail, locations: [{ location: REF }] })).toThrow()
  })
})

describe('moves', () => {
  it('know the five kinds', () => {
    for (const kind of ['receipt', 'delivery', 'internal', 'adjustment', 'scrap']) {
      expect(InventoryMoveListSchema.parse(list({ ...MOVE, kind })).items[0]?.kind).toBe(kind)
    }
    expect(() => InventoryMoveListSchema.parse(list({ ...MOVE, kind: 'return' }))).toThrow()
    rejectsExtraKey(InventoryMoveListSchema.shape.items.element, MOVE)
  })
})

describe('pickings', () => {
  it('list items and details parse; the detail carries lines, actions and the source', () => {
    expect(InventoryPickingListSchema.parse(list(PICKING))).toEqual(list(PICKING))
    expect(InventoryPickingDetailSchema.parse(PICKING_DETAIL)).toEqual(PICKING_DETAIL)
    expect(() => InventoryPickingDetailSchema.parse({ ...PICKING_DETAIL, actions: { edit: true } })).toThrow()
    expect(() => InventoryPickingDetailSchema.parse({ ...PICKING_DETAIL, state: 'open' })).toThrow()
    rejectsExtraKey(InventoryPickingDetailSchema, PICKING_DETAIL)
  })

  const CREATE = { source_location_id: 8, destination_location_id: 9, lines: [{ product_id: 1, quantity: 2 }] }

  it('create needs two locations and one to a hundred positive lines', () => {
    expect(InventoryPickingCreateSchema.parse(CREATE)).toEqual(CREATE)
    expect(() => InventoryPickingCreateSchema.parse({ ...CREATE, lines: [] })).toThrow()
    expect(() => InventoryPickingCreateSchema.parse({ ...CREATE, lines: [{ product_id: 1, quantity: 0 }] })).toThrow()
    const hundred = Array.from({ length: INVENTORY_LIMITS.pickingLines }, () => ({ product_id: 1, quantity: 1 }))
    expect(InventoryPickingCreateSchema.parse({ ...CREATE, lines: hundred }).lines).toHaveLength(100)
    expect(() => InventoryPickingCreateSchema.parse({ ...CREATE, lines: [...hundred, hundred[0]] })).toThrow()
    expect(() => InventoryPickingCreateSchema.parse({ ...CREATE, kind: 'receipt' })).toThrow()
  })

  it('patch changes a draft in part and refuses an empty change', () => {
    expect(InventoryPickingPatchSchema.parse({ note: null })).toEqual({ note: null })
    expect(() => InventoryPickingPatchSchema.parse({})).toThrow()
    expect(() => InventoryPickingPatchSchema.parse({ lines: [] })).toThrow()
  })

  it('validate takes optional per-line done quantities, zero allowed', () => {
    expect(InventoryPickingValidateSchema.parse({})).toEqual({})
    const body = { lines: [{ line_id: 1, quantity: 0 }, { line_id: 2, quantity: 2.5 }] }
    expect(InventoryPickingValidateSchema.parse(body)).toEqual(body)
    expect(() => InventoryPickingValidateSchema.parse({ lines: [{ line_id: 1, quantity: -1 }] })).toThrow()
    expect(() => InventoryPickingValidateSchema.parse({ lines: [] })).toThrow()
  })
})

describe('adjustments', () => {
  const line = { product_id: 1, count: 0 }

  it('list the applied lines', () => {
    expect(InventoryAdjustmentListSchema.parse(list(ADJUSTMENT))).toEqual(list(ADJUSTMENT))
    expect(() => InventoryAdjustmentListSchema.parse(list({ ...ADJUSTMENT, counted: -1 }))).toThrow()
  })

  it('create accepts a zero count and up to a hundred lines', () => {
    expect(InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: [line] }).lines).toEqual([line])
    const hundred = Array.from({ length: INVENTORY_LIMITS.adjustmentLines }, () => line)
    expect(InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: hundred }).lines).toHaveLength(100)
    expect(() => InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: [...hundred, line] })).toThrow()
    expect(() => InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: [] })).toThrow()
  })

  it('create refuses a negative count and an unknown key', () => {
    expect(() => InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: [{ product_id: 1, count: -1 }] })).toThrow()
    expect(() => InventoryAdjustmentCreateSchema.parse({ location_id: 8, lines: [line], cost: 1 })).toThrow()
  })
})

describe('scraps', () => {
  it('list and create', () => {
    expect(InventoryScrapListSchema.parse(list(SCRAP))).toEqual(list(SCRAP))
    expect(InventoryScrapCreateSchema.parse({ product_id: 1, location_id: 8, quantity: 1 }).quantity).toBe(1)
    expect(() => InventoryScrapCreateSchema.parse({ product_id: 1, location_id: 8, quantity: 0 })).toThrow()
    expect(() => InventoryScrapCreateSchema.parse({ product_id: 1, location_id: 8, quantity: 1, reason: '' })).toThrow()
  })
})

describe('error details', () => {
  it('negative_stock names each product, location and the quantity it would be left with', () => {
    const details = { items: [{ product: REF, location: REF, quantity_after: -3 }] }
    expect(InventoryNegativeStockDetailsSchema.parse(details)).toEqual(details)
    expect(() => InventoryNegativeStockDetailsSchema.parse({ items: [{ product: REF, location: REF, quantity_after: 1 }] })).toThrow()
  })

  it('negative_stock_exists names the quants that already sit below zero', () => {
    const details = { items: [{ product: REF, location: REF, quantity: -1 }], hidden: 2 }
    expect(InventoryNegativeStockExistsDetailsSchema.parse(details)).toEqual(details)
    expect(InventoryNegativeStockExistsDetailsSchema.parse({ items: [], hidden: 1 })).toEqual({ items: [], hidden: 1 })
    expect(() => InventoryNegativeStockExistsDetailsSchema.parse({ items: [{ product: REF, location: REF, quantity_after: -1 }], hidden: 0 })).toThrow()
    expect(() => InventoryNegativeStockExistsDetailsSchema.parse({ items: [] })).toThrow()
  })
})
