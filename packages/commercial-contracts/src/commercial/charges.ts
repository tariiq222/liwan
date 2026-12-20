import { z } from 'zod'
import { cadenceSchema, entitlementSnapshotSchema, quoteLineSchema } from './schemas.js'

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const count = z.number().int().min(0).max(Number.MAX_SAFE_INTEGER)
const periodSchema = z.strictObject({ start: isoDate, end: isoDate })

/** One line charged now, in the minor units of the charge's currency. */
const chargeLineSchema = z.strictObject({
  key: z.string(), kind: quoteLineSchema.shape.kind, description: z.string(), quantity: count, amount_minor: count,
  period_start: isoDate, period_end: isoDate,
  /** What priced the line: the record its invoice line names. */
  source_id: z.uuid(),
  ai_topup: quoteLineSchema.shape.ai_topup,
})

/**
 * What a customer is asked to pay now and why, whoever worked it out. Orders, invoices, renewals and notices read this and never what produced it.
 * A charge of zero has no lines.
 */
export const chargeSchema = z.strictObject({
  id: z.string(), customer_id: z.string(), subscription_id: z.string().nullable(), expected_subscription_revision: z.number().int().min(0),
  currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  lines: z.array(chargeLineSchema), subtotal_minor: count, tax_minor: count, total_minor: count,
  effective_date: isoDate, period: periodSchema,
  /** What the next cycle costs, tax included. */
  recurring_total_minor: count,
  expires_at: z.string(), digest: z.string().regex(/^[a-f0-9]{64}$/),
}).refine(c => c.total_minor === c.subtotal_minor + c.tax_minor && c.total_minor === c.lines.reduce((sum, l) => sum + l.amount_minor, 0), 'charge_total_mismatch')

/**
 * What an order delivers: the compiled entitlement and the period it runs for. `source` names what it was sold from and at what unit prices.
 * An order copies it into the snapshot without reading it; the code that renews or lists the subscription reads it there, such as `pricing`.
 */
export const chargeTargetSchema = z.strictObject({
  entitlement: entitlementSnapshotSchema, cadence: cadenceSchema,
  period_start: isoDate, period_end: isoDate, term_start: isoDate, term_end: isoDate,
  extra_branch_count: count, included_extra_branches: count,
  source: z.record(z.string(), z.unknown()),
})

export type Charge = z.infer<typeof chargeSchema>
export type ChargeTarget = z.infer<typeof chargeTargetSchema>
