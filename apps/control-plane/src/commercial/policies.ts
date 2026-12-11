import type { Pool, PoolClient } from 'pg'
import { pricingPolicySchema, type PricingPolicy } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './lifecycle.js'

/**
 * The control plane issues no tax invoice yet (its invoices are `official_tax_invoice: false`), so a plan pinned to a
 * VAT policy would charge VAT with no tax invoice to carry it. While this is false, a `vat_exclusive` policy is
 * refused for plans (create, edit, publish), for every sale or renewal that would price one, and hidden from the
 * public offers: `loadPublicPlanOffer` (signup and public pricing) treats such a plan as unavailable, and the trial-end
 * preview and notices (`trial-preview.ts`, `trial-notices.ts`) show no price for it.
 * Remove this constant, `vatPolicyIssue`, `pinnedPolicyIssue` and `assertPolicyIssuable`, and those call sites, when the
 * tax-invoice path exists.
 */
export const CONTROL_PLANE_ISSUES_TAX_INVOICES = false

export const VAT_POLICY_UNSUPPORTED = 'vat_policy_unsupported'

/** The plan issue a pinned policy raises, or null when the policy can be sold. */
export const vatPolicyIssue = (taxKind: string) =>
  taxKind === 'vat_exclusive' && !CONTROL_PLANE_ISSUES_TAX_INVOICES ? { code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' } : null

/** Refuses a priced sale or renewal under a policy the control plane cannot invoice. */
export function assertPolicyIssuable(policy: PricingPolicy) {
  const issue = vatPolicyIssue(policy.tax.kind)
  if (issue) throw new CommercialHttpError(issue.code, 422, issue.field, [issue])
}

/** The issue a stored pinned policy raises, for readers that do not price (offers, previews, notices). */
export async function pinnedPolicyIssue(client: Pick<PoolClient, 'query'>, policyRevisionId: string) {
  const row = (await client.query('SELECT tax_kind FROM pricing_policy_revisions WHERE id=$1', [policyRevisionId])).rows[0]
  return row ? vatPolicyIssue(row.tax_kind) : null
}

export function policyWire(row: Record<string, any>): PricingPolicy {
  return pricingPolicySchema.parse({
    id: row.id, timezone: row.timezone, rounding: row.rounding,
    tax: row.tax_kind === 'vat_exclusive' ? { kind: 'vat_exclusive', rate_bps: row.tax_rate_bps } : { kind: 'none' },
  })
}
export async function listPolicies(pool: Pool) {
  const r = await pool.query("SELECT * FROM pricing_policy_revisions WHERE status='approved' ORDER BY created_at,id")
  return { items: r.rows.map(policyWire), total: r.rowCount ?? 0 }
}
export async function getPolicy(pool: Pool, id: string): Promise<PricingPolicy> {
  const r = await pool.query("SELECT * FROM pricing_policy_revisions WHERE id=$1 AND status='approved'", [id])
  if (!r.rowCount) throw new CommercialHttpError('policy_missing', 404)
  return policyWire(r.rows[0])
}
