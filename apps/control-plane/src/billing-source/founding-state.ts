import type { Pool, PoolClient } from 'pg'
import { normalizeWorkspaceSlug } from '@liwan/commercial-contracts'
import { tenantRetiringSql } from '../commercial/tenant-deletion-read.js'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import type { SupportAccount } from '../shared/founding-payload.js'
import { quarantinedOnboardingSql } from '../shared/onboarding.js'
import { foundingInput, type FoundingHeldCode, type FoundingInput } from './founding-profile.js'
import { openIssue } from './issues.js'
import { restrictiveConfirmed } from './lifecycle.js'
import type { BillingSourceContext, Queryable } from './mapping.js'

// What the database says about founding a workspace from a subscription (README section 16): whether it is on, whether a row may be founded,
// what holds it, and what an erased row keeps. No network and no write of the reservation: that is founding.ts.

/** `founding_mode`: the team binds the workspace, a row stored while founding was on, or one the team allowed. */
export type FoundingMode = 'by_hand' | 'auto' | 'confirmed'
/** `supportAccount` is set in the one process that founds, the shared worker: only it can compare a login with the team's. */
export type FoundingContext = BillingSourceContext & { supportAccount?: SupportAccount }
/** Why a row that may be founded is not: a code for the team and for Liwan, never a value. */
export type FoundingHold = FoundingHeldCode | 'workspace_slug_unavailable' | 'customer_has_workspace' | 'catalog_missing'
type FoundingRow = { subscription_id: string; revision: number; pull_seen_revision: number | null; founding_mode: FoundingMode; snapshot: SubscriptionSnapshot }

/** The base tier a workspace is built on; its first release brings what the subscription sells. */
export const FOUNDING_TIER = 'core'

/** Records since when the worker founds workspaces, or that it does not: a subscription first stored while it is set gets the mode `auto`. */
export async function recordFoundingSwitch(pool: Pick<Pool, 'query'>, enabled: boolean): Promise<void> {
  await pool.query(enabled ? 'UPDATE control_plane_state SET founding_enabled_since=now() WHERE founding_enabled_since IS NULL'
    : 'UPDATE control_plane_state SET founding_enabled_since=NULL WHERE founding_enabled_since IS NOT NULL')
}

export async function foundingEnabled(client: Queryable): Promise<boolean> {
  return (await client.query('SELECT 1 FROM control_plane_state WHERE founding_enabled_since IS NOT NULL')).rowCount === 1
}

/** The mode and the status let founding create this unbound row's workspace. */
export const mayBeFounded = (row: Pick<FoundingRow, 'founding_mode' | 'snapshot'>): boolean =>
  row.founding_mode !== 'by_hand' && (row.snapshot.status === 'founding' || row.snapshot.status === 'active')

/** The same, and a pull saw the row at its revision: an event alone, which a leaked secret could forge, founds nothing. */
export const mayBeReserved = (row: Pick<FoundingRow, 'founding_mode' | 'snapshot' | 'revision' | 'pull_seen_revision'>): boolean =>
  mayBeFounded(row) && restrictiveConfirmed(row)

/** The version of the newest published release, which the first release is compiled from, when its catalog still builds the base tier. */
async function foundingCatalog(client: Queryable): Promise<string | undefined> {
  const newest = (await client.query(`SELECT r.catalog_version,e.solution FROM (SELECT * FROM catalog_releases ORDER BY created_at DESC,id LIMIT 1) r
    JOIN catalog_entries e ON e.version=r.catalog_version AND e.status='published'`)).rows[0]
  return newest?.solution.tiers.some((tier: { id: string }) => tier.id === FOUNDING_TIER) ? newest.catalog_version : undefined
}

/**
 * The customer already has a workspace, or one on its way: another subscription of the same Liwan customer is bound and not ended, or a
 * customer here with the same administrator has a workspace in use or a first order not finished. A workspace whose own Liwan subscription
 * ended, or that is being deleted, does not count: a returning customer gets a new one.
 */
async function customerHasWorkspace(client: Queryable, row: FoundingRow, login: string): Promise<boolean> {
  return (await client.query(`SELECT EXISTS (SELECT 1 FROM billing_source_subscriptions s WHERE s.subscription_id<>$1 AND s.control_tenant_id IS NOT NULL
      AND s.status<>'ended' AND s.snapshot#>>'{customer,id}'=$2)
    OR EXISTS (SELECT 1 FROM customers c WHERE lower(c.admin_login)=lower($3) AND (
      (c.tenant_id IS NOT NULL AND NOT ${tenantRetiringSql('c.id')}
        AND NOT EXISTS (SELECT 1 FROM entitlement_state e WHERE e.control_tenant_id=c.tenant_id AND e.status='ended')
        AND NOT EXISTS (SELECT 1 FROM billing_source_subscriptions b WHERE b.control_tenant_id=c.tenant_id AND b.status='ended'))
      OR EXISTS (SELECT 1 FROM orders o WHERE o.customer_id=c.id AND o.kind='new' AND NOT o.cancelled AND o.fulfillment_state<>'applied'
        AND o.payment_state NOT IN ('refund_pending','refunded')))) AS found`,
  [row.subscription_id, String(row.snapshot.customer.id), login])).rows[0].found
}

/** What the workspace of this row is founded with, or the first thing that holds it. The evaluation and the reservation ask the same question. */
export async function decideFounding(client: Queryable, row: FoundingRow, team: SupportAccount): Promise<{ held: FoundingHold } | (FoundingInput & { catalogVersion: string })> {
  const founding = foundingInput(row.snapshot, team)
  if ('held' in founding) return founding
  const { slug, admin_login: login } = founding.input
  if (slug && (await client.query('SELECT 1 FROM workspace_slugs WHERE slug=$1', [slug])).rowCount) return { held: 'workspace_slug_unavailable' }
  if (row.founding_mode !== 'confirmed' && await customerHasWorkspace(client, row, login)) return { held: 'customer_has_workspace' }
  const catalogVersion = await foundingCatalog(client)
  return catalogVersion ? { ...founding, catalogVersion } : { held: 'catalog_missing' }
}

/** A founding still under way, which the next one waits for. A quarantined one does not count: it spoils its own customer only. */
export async function foundingUnderWay(client: Queryable): Promise<boolean> {
  return (await client.query(`SELECT 1 FROM shared_onboardings o LEFT JOIN shared_jobs j ON j.id=o.job_id
    WHERE o.founding_sha256 IS NOT NULL AND o.stage<>'active' AND NOT COALESCE(${quarantinedOnboardingSql('o', 'j')},false) LIMIT 1`)).rowCount === 1
}

/** What the snapshot asks for and the founded workspace does not have, by name: both are frozen when it is reserved. Empty for any other tenant. */
export async function foundingDrift(client: Queryable, tenantId: string, snapshot: SubscriptionSnapshot): Promise<string[]> {
  const built = (await client.query("SELECT admin_login,split_part(host,'.',1) AS slug FROM shared_onboardings WHERE control_tenant_id=$1 AND founding_sha256 IS NOT NULL", [tenantId])).rows[0]
  if (!built) return []
  const { admin, workspace_slug: slug } = snapshot
  return [...(built.admin_login !== null && admin.login.toLowerCase() !== built.admin_login.toLowerCase() ? ['admin_login'] : []),
    ...(slug != null && normalizeWorkspaceSlug(slug) !== built.slug ? ['workspace_slug'] : [])]
}

/** Adds names to the open `founding_skipped` issue of the subscription: what the workspace was founded without, first here and then in Odoo. */
export async function noteFoundingSkipped(client: Queryable, subscriptionId: string, names: readonly string[]): Promise<void> {
  if (!names.length) return
  const subject = `subscription:${subscriptionId}`
  const open = (await client.query("SELECT detail->>'fields' AS fields FROM billing_source_issues WHERE kind='founding_skipped' AND subject=$1 AND resolved_at IS NULL", [subject])).rows[0]
  const fields = new Set([...(open?.fields?.split(',') ?? []), ...names])
  await openIssue(client, { kind: 'founding_skipped', subject, detail: { fields: [...fields].join(',') } })
}

/**
 * The snapshot without its customer's personal values: `SNAPSHOT_PERSONAL` of Liwan (liwan_subscriptions/models/integration_registry.py), so
 * a row erased on both sides compares equal, and the chosen address, which may be the company's name.
 */
export function maskSnapshot(snapshot: SubscriptionSnapshot): SubscriptionSnapshot {
  return {
    ...snapshot,
    customer: { ...snapshot.customer, external_ref: null },
    company_profile: { name: 'Erased', legal_name: null, tax_number: null, commercial_registration: null, address: null, phone: null, email: null, logo_url: null },
    admin: { name: 'Erased', login: 'erased' },
    ...(snapshot.workspace_slug === undefined ? {} : { workspace_slug: null }),
    customer_portal_url: null,
  }
}

/**
 * Replaces the personal values of the snapshot that feeds this tenant and marks its row, so every later snapshot is stored masked too. The row
 * is the first lock of this writer's order: call it before any other lock is held. Nothing happens for a tenant no subscription is bound to.
 */
export async function eraseSnapshot(client: PoolClient, tenantId: string): Promise<void> {
  const row = (await client.query('SELECT subscription_id,snapshot FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0]
  if (!row) return
  await client.query('UPDATE billing_source_subscriptions SET snapshot=$2::jsonb,erased_at=COALESCE(erased_at,clock_timestamp()) WHERE subscription_id=$1',
    [row.subscription_id, JSON.stringify(maskSnapshot(row.snapshot))])
}
