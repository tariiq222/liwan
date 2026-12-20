import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { branchBillingCounts, type Branch, type BranchSummary } from '@liwan/commercial-contracts'
import { CommercialHttpError, iso } from './lifecycle.js'
import { unresolvedFreeBaseLock } from './free-base.js'

type Db = Pool | PoolClient

/**
 * The places an agreement gives for extra branches: the included ones or the purchased number, whichever is larger. The tenant fills, frees and
 * refills them alone; adding, archiving and restoring never change the applied configuration, the purchased number or any price.
 */
export const branchPlaces = (applied: { extra_branch_count: number; included_extra_branches: number }): number => Math.max(applied.included_extra_branches, applied.extra_branch_count)

/** A customer places only a change that leaves the configuration as applied: the same purchased number and nothing to pay (403 `self_change_disabled`). */
export function assertCoveredBranchChange(applied: { extra_branch_count: number }, requested: { extra_branches: number; due_now_minor?: number }): void {
  if (requested.extra_branches !== applied.extra_branch_count || (requested.due_now_minor ?? 0) !== 0) throw new CommercialHttpError('self_change_disabled', 403)
}

/** Going over the places is the only thing the tenant is refused (403 `self_change_disabled`): more places are sales' to sell. */
export function assertWithinPlaces(applied: { extra_branch_count: number; included_extra_branches: number }, live: number): void {
  if (live > branchPlaces(applied)) throw new CommercialHttpError('self_change_disabled', 403)
}

const toBranch = (r: any): Branch => ({
  id: r.id, subscription_id: r.subscription_id, tenant_id: r.tenant_id ?? '', name: r.name, kind: r.kind,
  billing: r.billing, state: r.state, odoo_company_id: r.odoo_company_id ?? null, order_id: r.order_id ?? null,
  read_only: r.read_only === true,
  activated_at: r.activated_at ? String(iso(r.activated_at)) : null, archived_at: r.archived_at ? String(iso(r.archived_at)) : null,
})

async function allowances(db: Db, subscription_id: string): Promise<{ free: number; limit: number | null; paid?: number; places: number }> {
  const r = await db.query(
    `SELECT rv.snapshot FROM subscriptions s JOIN subscription_revisions rv ON rv.id=COALESCE(s.applied_revision_id,s.target_revision_id) WHERE s.id=$1`, [subscription_id])
  if (!r.rowCount) return { free: 0, limit: null, places: 0 }
  const snap = r.rows[0].snapshot ?? {}
  const free = Number(snap.included_extra_branches ?? 0)
  const lim = snap.entitlement?.features?.['branches.extra_limit'] ?? snap.entitlements?.features?.['branches.extra_limit']
  const places = Math.max(Number.isFinite(free) ? Math.max(0, free) : 0, Number(snap.extra_branch_count ?? 0))
  return { free: Number.isFinite(free) ? Math.max(0, free) : 0, limit: typeof lim === 'number' ? lim : null, paid: snap.trial_end ? Number(snap.pricing?.paid_extra_branches ?? 0) : undefined, places }
}

async function subscriptionBranches(db: Db, subscription_id: string): Promise<any[]> {
  const r = await db.query(
    `SELECT * FROM commercial_branches WHERE subscription_id=$1 ORDER BY (kind='hq') DESC, created_at, id`, [subscription_id])
  return r.rows
}

/**
 * The branches a subscription is billed for: a read-only branch (kept above the limit after a trial) is not billed and holds no
 * capacity. The quote, the reservation and the restore all count this one population, so a quote can never disagree with its order.
 */
const billedBranches = (rows: any[]): any[] => rows.filter(row => !row.read_only)
const billedExtras = (rows: any[]): any[] => billedBranches(rows).filter(b => b.kind === 'extra' && (b.state === 'active' || b.state === 'pending'))

export async function listBranches(pool: Db, subscription_id: string): Promise<BranchSummary> {
  const rows = await subscriptionBranches(pool, subscription_id)
  const { free, limit, paid, places } = await allowances(pool, subscription_id)
  const counts = branchBillingCounts(billedBranches(rows), free)
  return {
    items: rows.map(toBranch), total: rows.length, hq: 1,
    free_extra_used: counts.free_used, free_extra_allowed: free, paid: paid ?? counts.paid, limit,
    places, places_used: billedExtras(rows).length,
  }
}

/** Active or pending extra branches: the real set, whatever the subscription is billed for. */
export async function extraBranchCount(db: Db, subscription_id: string): Promise<number> {
  return (await db.query("SELECT count(*)::int AS n FROM commercial_branches WHERE subscription_id=$1 AND kind='extra' AND state IN ('active','pending')", [subscription_id])).rows[0].n
}

export async function requestedExtraBranches(pool: Db, input: { subscription_id: string; add: number; archive: string[]; restore?: string[] }): Promise<number> {
  // Between the lapse and the applied lock the customer's applied configuration is still the paid trial, which a branch change
  // would be priced and recorded against. It waits for the lock, whose zero-value order is already on its way.
  const sub = (await pool.query('SELECT s.id,s.applied_revision_id,r.snapshot FROM subscriptions s LEFT JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1', [input.subscription_id])).rows[0]
  if (sub?.applied_revision_id && await unresolvedFreeBaseLock(pool, sub)) throw new CommercialHttpError('lock_pending', 409, 'subscription_id')
  const rows = await subscriptionBranches(pool, input.subscription_id)
  const restoring = [...new Set(input.restore ?? [])]
  for (const id of restoring) {
    const b = rows.find(x => x.id === id)
    if (!b || b.kind !== 'extra') throw new CommercialHttpError('branch_not_found', 404, 'restore')
    if (b.state !== 'archived' || b.odoo_company_id === null) throw new CommercialHttpError('branch_not_archived', 409, 'restore')
    // The name must still be free: a branch added since owns it.
    if (rows.some(x => x.id !== id && x.state !== 'archived' && String(x.name).toLowerCase() === String(b.name).toLowerCase())) throw new CommercialHttpError('branch_name_taken', 409, 'restore')
  }
  for (const id of new Set(input.archive)) {
    const b = rows.find(x => x.id === id)
    if (!b || b.kind !== 'extra') throw new CommercialHttpError('branch_not_found', 404, 'archive')
  }
  const billedNow = billedExtras(rows)
  const archiving = billedNow.filter(b => new Set(input.archive).has(b.id)).length
  const current = billedNow.length
  const pricing = sub?.snapshot?.pricing
  const billed = pricing ? Number(sub.snapshot.included_extra_branches ?? 0) + Number(pricing.paid_extra_branches ?? 0) : current
  const activations = input.add + restoring.length
  if (!sub?.snapshot?.trial_end) {
    const projected = current - archiving + activations
    // Branches added or restored never lower what is purchased: sold places that hold no branch yet stay sold (`billed`). Only an archive by sales does.
    return activations ? Math.max(projected, billed) : Math.min(projected, billed)
  }
  return activations ? Math.min(current, billed) + activations : Math.min(current - archiving, billed)
}

/** The live extra branches (active or pending, not read-only) once a customer's add, archive and restore are done. */
export async function liveBranchesAfter(db: Db, input: { subscription_id: string; add: number; archive: string[]; restore: string[] }): Promise<number> {
  const live = billedExtras(await subscriptionBranches(db, input.subscription_id))
  const archiving = new Set(input.archive)
  return live.filter(b => !archiving.has(b.id)).length + input.add + new Set(input.restore).size
}

export async function reserveBranchesForOrder(client: PoolClient, input: {
  order_id: string; subscription_id: string; tenant_id: string | null; adds: { name: string }[]; quoted_paid: number; operation_id: string
  /** A customer's order: the live extra branches may not pass these places, however the rows fall under the lock. */
  places?: number
}): Promise<Branch[]> {
  await client.query('SELECT id FROM subscriptions WHERE id=$1 FOR UPDATE', [input.subscription_id])
  const { free } = await allowances(client, input.subscription_id)
  const existing = await subscriptionBranches(client, input.subscription_id)
  let used = branchBillingCounts(billedBranches(existing), free).free_used
  const created: Branch[] = []
  for (const add of input.adds) {
    const billing = used < free ? 'free_extra' : 'paid'
    if (billing === 'free_extra') used++
    try {
      const r = await client.query(
        `INSERT INTO commercial_branches(id,subscription_id,tenant_id,name,kind,billing,state,order_id,operation_id)
         VALUES($1,$2,$3,$4,'extra',$5,'pending',$6,$7) RETURNING *`,
        [randomUUID(), input.subscription_id, input.tenant_id, add.name.trim(), billing, input.order_id, input.operation_id])
      created.push(toBranch(r.rows[0]))
    } catch (e: any) {
      if (e?.code === '23505') throw new CommercialHttpError('branch_name_taken', 409, 'name')
      throw e
    }
  }
  const afterRows = billedBranches(await subscriptionBranches(client, input.subscription_id))
  if (input.places !== undefined && billedExtras(afterRows).length > input.places) throw new CommercialHttpError('self_change_disabled', 403)
  if (branchBillingCounts(afterRows, free).paid !== input.quoted_paid) throw new CommercialHttpError('requote_required', 409)
  return created
}

export async function archiveBranches(client: PoolClient, input: { subscription_id: string; ids: string[] }): Promise<Branch[]> {
  if (!input.ids.length) return []
  const r = await client.query(
    `UPDATE commercial_branches SET state='archived', archived_at=now()
     WHERE subscription_id=$1 AND kind='extra' AND id=ANY($2::uuid[]) AND state<>'archived' RETURNING *`,
    [input.subscription_id, input.ids])
  return r.rows.map(toBranch)
}

/**
 * Reserves archived branches for a restore order: they go back to pending (their Odoo company is kept) and count
 * against capacity again, priced like added branches. The paid count must equal the quote's, else the quote is stale.
 */
export async function restoreBranchesForOrder(client: PoolClient, input: { order_id: string; subscription_id: string; ids: string[]; quoted_paid: number; operation_id: string; places?: number }): Promise<Branch[]> {
  await client.query('SELECT id FROM subscriptions WHERE id=$1 FOR UPDATE', [input.subscription_id])
  const { free } = await allowances(client, input.subscription_id)
  let used = branchBillingCounts(billedBranches(await subscriptionBranches(client, input.subscription_id)), free).free_used
  const restored: Branch[] = []
  for (const id of input.ids) {
    const billing = used < free ? 'free_extra' : 'paid'
    if (billing === 'free_extra') used++
    try {
      const r = await client.query(
        `UPDATE commercial_branches SET state='pending', read_only=false, archived_at=NULL, order_id=$3, operation_id=$4, billing=$5
         WHERE id=$1 AND subscription_id=$2 AND kind='extra' AND state='archived' AND odoo_company_id IS NOT NULL RETURNING *`,
        [id, input.subscription_id, input.order_id, input.operation_id, billing])
      if (!r.rowCount) throw new CommercialHttpError('branch_not_archived', 409, 'restore')
      restored.push(toBranch(r.rows[0]))
    } catch (e: any) {
      if (e?.code === '23505') throw new CommercialHttpError('branch_name_taken', 409, 'restore')
      throw e
    }
  }
  const afterRows = billedBranches(await subscriptionBranches(client, input.subscription_id))
  if (input.places !== undefined && billedExtras(afterRows).length > input.places) throw new CommercialHttpError('self_change_disabled', 403)
  if (branchBillingCounts(afterRows, free).paid !== input.quoted_paid) throw new CommercialHttpError('requote_required', 409)
  return restored
}

export async function activateBranches(client: PoolClient, input: { order_id: string; bindings: { branch_id: string; odoo_company_id: number }[] }): Promise<Branch[]> {
  const out: Branch[] = []
  for (const b of input.bindings) {
    const r = await client.query(
      `UPDATE commercial_branches SET state='active', odoo_company_id=$3, activated_at=now()
       WHERE id=$1 AND order_id=$2 AND state='pending' AND tenant_id IS NOT NULL RETURNING *`, [b.branch_id, input.order_id, b.odoo_company_id])
    if (!r.rowCount) throw new CommercialHttpError('branch_not_pending', 409)
    out.push(toBranch(r.rows[0]))
  }
  return out
}
