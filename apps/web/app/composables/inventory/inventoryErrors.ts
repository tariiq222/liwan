import { InventoryNegativeStockDetailsSchema, InventoryNegativeStockExistsDetailsSchema, type InventoryNegativeStockDetails } from '@liwan/contracts'

interface Refusal { status?: number; code?: string; field?: string; details?: unknown }

/** One product held below zero in one location, as the 422 lists it: `quantity` is what is (or would be) left. */
export interface NegativeStockItem { product: string; location: string; quantity: number }

/** The products and locations a `negative_stock` refusal lists (a move that would leave stock below zero); empty for any other refusal. */
export function negativeStockItems(error: unknown): NegativeStockItem[] {
  const failure = error as Refusal | null
  if (failure?.status !== 422) return []
  if (failure.code === 'negative_stock') {
    const parsed = InventoryNegativeStockDetailsSchema.safeParse(failure.details)
    return parsed.success ? fromAfter(parsed.data) : []
  }
  if (failure.code === 'negative_stock_exists') {
    const parsed = InventoryNegativeStockExistsDetailsSchema.safeParse(failure.details)
    return parsed.success ? parsed.data.items.map(item => ({ product: item.product.name, location: item.location.name, quantity: item.quantity })) : []
  }
  return []
}
/** How many negative quantities a `negative_stock_exists` refusal leaves unnamed because the caller reads nothing where they sit; 0 for any other refusal. */
export function negativeStockHidden(error: unknown): number {
  const failure = error as Refusal | null
  if (failure?.status !== 422 || failure.code !== 'negative_stock_exists') return 0
  const parsed = InventoryNegativeStockExistsDetailsSchema.safeParse(failure.details)
  return parsed.success ? parsed.data.hidden : 0
}
const fromAfter = (details: InventoryNegativeStockDetails): NegativeStockItem[] =>
  details.items.map(item => ({ product: item.product.name, location: item.location.name, quantity: item.quantity_after }))

const CODE_KEYS: Record<string, string> = {
  negative_stock: 'negativeStock',
  negative_stock_exists: 'negativeStockExists',
  invalid_state: 'invalidState',
  product_in_use: 'productInUse',
  location_in_use: 'locationInUse',
  not_storable: 'notStorable',
}

/** The locale key of a refusal the inventory screens explain in their own words; null for one the generic message covers. */
export function inventoryErrorKey(error: unknown): string | null {
  const failure = error as Refusal | null
  if (failure?.status === 422 && failure.code && failure.code in CODE_KEYS) return `inventory.errors.${CODE_KEYS[failure.code]}`
  if (failure?.status === 403 && failure.code === 'feature_not_included') return 'inventory.errors.featureNotIncluded'
  if (failure?.status === 403) return 'inventory.errors.forbidden'
  if (failure?.status === 404) return 'inventory.errors.notFound'
  // An outdated count (stock moved while it was being counted) or a settings revision that is stale.
  if (failure?.status === 409) return 'inventory.errors.conflict'
  return null
}

type Translate = (key: string) => string

/** The message of a refused write: the inventory wording when there is one, else the server's text, else the generic one. */
export function inventoryErrorMessage(error: unknown, t: Translate, fallback: (error: unknown) => string): string {
  const key = inventoryErrorKey(error)
  return key ? t(key) : fallback(error)
}
