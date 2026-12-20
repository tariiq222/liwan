import { z } from 'zod'
import { Id } from './shared'

// The `liwan_inventory_finance` bridge: how stock is valued (the two settings keys, tenant-wide) and the periodic closing that
// books the valuation. Every key it adds to the settings is optional there, because the bridge adds it only while Finance is
// installed and included in the plan (R8, R10). Field for field with odoo-addons/liwan_inventory_finance/serializers.

/** How stock is booked: `periodic` posts nothing until a closing, `real_time` posts with each valued move. */
export const InventoryValuationSchema = z.enum(['periodic', 'real_time'])
/** How a product's unit cost is found: its fixed `standard` cost, the `average` of receipts or `fifo` (oldest receipts first). */
export const InventoryCostMethodSchema = z.enum(['standard', 'average', 'fifo'])

/** The settings of the bridge, read and written with the inventory settings; absent while the tenant has no Finance. */
export const InventoryFinanceSettingsShape = {
  valuation: InventoryValuationSchema,
  cost_method: InventoryCostMethodSchema,
  // Whether this session may change them: both capabilities, in the working and the root company.
  can_manage_valuation: z.boolean(),
} as const

const Day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const Amount = z.number().nonnegative()

/** Why a real-time valuation cannot start: the stock journal and the two accounts the chart must name. */
export const InventoryStockAccountSchema = z.enum(['stock_journal', 'stock_valuation_account', 'stock_variation_account'])

/** Why the closing cannot be posted for the date asked. */
export const InventoryClosingBlockerSchema = z.enum([
  'period_locked', 'stock_accounts_missing', 'date_before_last_closing', 'date_in_future', 'nothing_to_close',
])

/** One line the closing posts (or would post): an account with the debit or the credit it takes. */
export const InventoryClosingLineSchema = z.object({
  account: z.object({ id: Id, code: z.string(), name: z.string() }).strict(),
  debit: Amount,
  credit: Amount,
}).strict()

export const InventoryClosingTotalsSchema = z.object({ debit: Amount, credit: Amount }).strict()

/**
 * `GET /inventory/valuation`: the valuation in force, whether it can be booked, what holds stock (which blocks switching
 * while the books are open), whether sales already reduce stock, and where the closing of the working company stands.
 */
export const InventoryValuationStateSchema = z.object({
  valuation: InventoryValuationSchema,
  cost_method: InventoryCostMethodSchema,
  readiness: z.object({ ready: z.boolean(), missing: z.array(InventoryStockAccountSchema) }).strict(),
  deliveries_enabled: z.boolean(),
  in_use: z.object({ stock_on_hand: z.number().int().nonnegative(), open_period_moves: z.number().int().nonnegative() }).strict(),
  closing: z.object({
    last_date: Day.nullable(),
    // True when a preview today has lines to post.
    due: z.boolean(),
    lines: z.number().int().nonnegative(),
    total_debit: Amount,
  }).strict(),
  can_close: z.boolean(),
}).strict()

/** `GET /inventory/valuation/closing-preview?date=`: the lines a closing would post; the post repeats the `digest`. */
export const InventoryClosingPreviewSchema = z.object({
  date: Day,
  lines: z.array(InventoryClosingLineSchema),
  totals: InventoryClosingTotalsSchema,
  digest: z.string().min(1),
  blockers: z.array(InventoryClosingBlockerSchema),
}).strict()

/** `POST /inventory/valuation/closing`: the date (today when left out) and the digest of the preview the caller reviewed. */
export const InventoryClosingBodySchema = z.object({ date: Day.optional(), digest: z.string().min(1) }).strict()

/** The posted closing: its entry in finance and the lines and totals it booked. */
export const InventoryClosingPostSchema = z.object({
  entry: z.object({ id: Id, name: z.string().min(1), date: Day }).strict(),
  lines: z.array(InventoryClosingLineSchema),
  totals: InventoryClosingTotalsSchema,
}).strict()

export type InventoryValuation = z.infer<typeof InventoryValuationSchema>
export type InventoryCostMethod = z.infer<typeof InventoryCostMethodSchema>
export type InventoryStockAccount = z.infer<typeof InventoryStockAccountSchema>
export type InventoryClosingBlocker = z.infer<typeof InventoryClosingBlockerSchema>
export type InventoryClosingLine = z.infer<typeof InventoryClosingLineSchema>
export type InventoryValuationState = z.infer<typeof InventoryValuationStateSchema>
export type InventoryClosingPreview = z.infer<typeof InventoryClosingPreviewSchema>
export type InventoryClosingBody = z.infer<typeof InventoryClosingBodySchema>
export type InventoryClosingPost = z.infer<typeof InventoryClosingPostSchema>
