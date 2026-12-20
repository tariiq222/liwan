import { z } from 'zod'
import { cadenceSchema, capacityMapSchema, entitlementSnapshotSchema, quoteLineSchema } from './schemas.js'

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
 * What a customer is asked to pay now and why, whoever worked it out: an immutable record every order names. Orders, invoices, renewals and notices
 * read this and never what produced it. A charge of zero has no lines.
 */
export const chargeSchema = z.strictObject({
  id: z.string(), customer_id: z.string(), subscription_id: z.string().nullable(), expected_subscription_revision: z.number().int().min(0),
  currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  lines: z.array(chargeLineSchema), subtotal_minor: count, tax_minor: count, total_minor: count,
  effective_date: isoDate, period: periodSchema,
  /** What the next cycle costs, tax included. */
  recurring_total_minor: count,
  digest: z.string().regex(/^[a-f0-9]{64}$/),
}).refine(c => c.total_minor === c.subtotal_minor + c.tax_minor && c.total_minor === c.lines.reduce((sum, l) => sum + l.amount_minor, 0), 'charge_total_mismatch')
  .refine(c => c.period.start <= c.period.end && c.lines.every(l => l.period_start <= l.period_end), 'charge_period_reversed')

/**
 * What a subscription runs, whatever it was sold from: the record a subscription revision keeps and everything after the sale reads.
 * The places for extra branches are the included or the purchased number, the larger.
 */
export const appliedConfigurationSchema = z.strictObject({
  entitlement: entitlementSnapshotSchema,
  /** The applications, users and storage that were bought, and the limits agreed beside what the catalog declares. */
  apps: z.array(z.string()), users: count, storage_mb: count, limits: capacityMapSchema,
  extra_branch_count: count, included_extra_branches: count,
  currency: z.string().regex(/^[A-Z]{3}$/), exponent: z.number().int().min(0).max(4),
  /** What one cycle costs before tax, and the part of it that extra branches are. A cycle that costs nothing needs no invoice. */
  recurring_minor: count, extra_branches_minor: count,
  trial_days: count,
  cadence: cadenceSchema, period_start: isoDate, period_end: isoDate, term_start: isoDate, term_end: isoDate,
  /** What the vendor sold it as: the name reports and lists show, and the identity they group by. */
  sold_as: z.strictObject({ id: z.uuid(), name: z.string().min(1) }),
})

/**
 * What an order delivers. `source` names the revisions and unit prices it was sold from; an order copies it into the snapshot without reading it, and
 * only the code that prices the next sale or renewal reads it there.
 */
export const chargeTargetSchema = appliedConfigurationSchema.extend({ source: z.record(z.string(), z.unknown()) })

export type Charge = z.infer<typeof chargeSchema>
export type ChargeTarget = z.infer<typeof chargeTargetSchema>
export type AppliedConfiguration = z.infer<typeof appliedConfigurationSchema>
