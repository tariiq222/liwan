import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { branchBillingCounts, type Branch, type BranchSummary } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { iso } from './date-only.js'

type Db = Pool | PoolClient

/**
 * The places an agreement gives for extra branches: the included ones or the purchased number, whichever is larger. The tenant fills, frees and
 * refills them alone; adding, archiving and restoring never change the applied configuration, the purchased number or any price.
 */
export const branchPlaces = (applied: { extra_branch_count: number; included_extra_branches: number }): number => Math.max(applied.included_extra_branches, applied.extra_branch_count)

/** The branch limit a tenant is delivered: its places, unless the limit it already runs with is lower. An older configuration holds a sales ceiling there. */
export function deliveredPlaces(applied: { extra_branch_count: number; included_extra_branches: number; entitlement: { features: Record<string, unknown> } }): number {
  const limit = applied.entitlement.features['branches.extra_limit'], places = branchPlaces(applied)
  return typeof limit === 'number' ? Math.min(limit, places) : places
}

/** Going over the places is the only thing the tenant is refused (403 `self_change_disabled`): more places are sales' to sell. */
export function assertWithinPlaces(places: number, live: number): void {
  if (live > places) throw new CommercialHttpError('self_change_disabled', 403)
}

const toBranch = (r: any): Branch => ({
  id: r.id, subscription_id: r.subscription_id, tenant_id: r.tenant_id ?? '', name: r.name, kind: r.kind,
  billing: r.billing, state: r.state, odoo_company_id: r.odoo_company_id ?? null, order_id: r.order_id ?? null,
  read_only: r.read_only === true,
  activated_at: r.activated_at ? String(iso(r.activated_at)) : null, archived_at: r.archived_at ? String(iso(r.archived_at)) : null,
})

async function allowances(db: Db, subscription_id: string): Promise<{ free: number; limit: number | null; places: number }> {
  const r = await db.query(
    `SELECT rv.snapshot FROM subscriptions s JOIN subscription_revisions rv ON rv.id=COALESCE(s.applied_revision_id,s.target_revision_id) WHERE s.id=$1`, [subscription_id])
  if (!r.rowCount) return { free: 0, limit: null, places: 0 }
  const snap = r.rows[0].snapshot ?? {}
  const free = Number(snap.included_extra_branches ?? 0)
  const lim = snap.entitlement?.features?.['branches.extra_limit'] ?? snap.entitlements?.features?.['branches.extra_limit']
  const places = Math.max(Number.isFinite(free) ? Math.max(0, free) : 0, Number(snap.extra_branch_count ?? 0))
  return { free: Number.isFinite(free) ? Math.max(0, free) : 0, limit: typeof lim === 'number' ? lim : null, places }
}

async function subscriptionBranches(db: Db, subscription_id: string): Promise<any[]> {
  const r = await db.query(
    `SELECT * FROM commercial_branches WHERE subscription_id=$1 ORDER BY (kind='hq') DESC, created_at, id`, [subscription_id])
  return r.rows
}

/**
 * The branches a subscription is billed for: a read-only branch (kept above the limit by a restore) is not billed and holds no
 * capacity. The order, the reservation and the restore all count this one population, so they can never disagree.
 */
const billedBranches = (rows: any[]): any[] => rows.filter(row => !row.read_only)
const billedExtras = (rows: any[]): any[] => billedBranches(rows).filter(b => b.kind === 'extra' && (b.state === 'active' || b.state === 'pending'))

export async function listBranches(pool: Db, subscription_id: string): Promise<BranchSummary> {
  const rows = await subscriptionBranches(pool, subscription_id)
  const { free, limit, places } = await allowances(pool, subscription_id)
  const counts = branchBillingCounts(billedBranches(rows), free)
  return {
    items: rows.map(toBranch), total: rows.length, hq: 1,
    free_extra_used: counts.free_used, free_extra_allowed: free, paid: counts.paid, limit,
    places, places_used: billedExtras(rows).length,
  }
}

/** Refuses to archive or restore a branch that is not an extra branch of the subscription, is not in the state for it, or whose name is taken. */
export async function assertBranchesChangeable(db: Db, input: { subscription_id: string; archive: string[]; restore: string[] }): Promise<void> {
  const rows = await subscriptionBranches(db, input.subscription_id)
  for (const id of new Set(input.restore)) {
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
}

/** The live extra branches (active or pending, not read-only) once a customer's add, archive and restore are done. */
export async function liveBranchesAfter(db: Db, input: { subscription_id: string; add: number; archive: string[]; restore: string[] }): Promise<number> {
  const live = billedExtras(await subscriptionBranches(db, input.subscription_id))
  const archiving = new Set(input.archive)
  return live.filter(b => !archiving.has(b.id)).length + input.add + new Set(input.restore).size
}

export async function reserveBranchesForOrder(client: PoolClient, input: {
  order_id: string; subscription_id: string; tenant_id: string | null; adds: { name: string }[]; operation_id: string
  /** The live extra branches may not pass these places, however the rows fall under the lock. */
  places: number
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
  assertWithinPlaces(input.places, billedExtras(await subscriptionBranches(client, input.subscription_id)).length)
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
 * against the places again.
 */
export async function restoreBranchesForOrder(client: PoolClient, input: { order_id: string; subscription_id: string; ids: string[]; places: number; operation_id: string }): Promise<Branch[]> {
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
  assertWithinPlaces(input.places, billedExtras(await subscriptionBranches(client, input.subscription_id)).length)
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
