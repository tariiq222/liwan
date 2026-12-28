// liwan_inventory: warehouses, locations, stock on hand, the move ledger, pickings, counts and scrap.
// Field for field with odoo-addons/liwan_inventory/serializers. Cost and valuation reach the wire only through the
// `liwan_inventory_finance` bridge (finance.ts): the two settings keys, the valuation state and the periodic closing.
export { INVENTORY_LIMITS } from './shared'
export * from './adjustments'
export * from './errors'
export * from './finance'
export * from './locations'
export * from './moves'
export * from './pickings'
export * from './scraps'
export * from './settings'
export * from './stock'
export * from './warehouses'
export * from './products'
