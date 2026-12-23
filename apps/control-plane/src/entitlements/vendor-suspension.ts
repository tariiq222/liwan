import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { resumeSubscription, SUSPENDABLE, suspendSubscription } from '../commercial/suspension.js'
import { assertSubscriptionNotRetiring, isTenantRetiring } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { setVendorSuspension } from './operator-status.js'
import { onSharedRuntime, type TenantSource } from './source.js'

export { onSharedRuntime }

type Move = 'suspend' | 'resume'
type SuspensionReason = 'non_payment' | 'vendor'
export type SuspensionRequest = { tenant_id: string; move: Move; reason: string; actor: string; dry_run?: boolean }
export type SuspensionOutcome = {
  /** `would_change` is a dry run's answer; `unchanged` means there was nothing to move. */
  result: 'changed' | 'would_change' | 'unchanged'
  source: TenantSource
  /** The billing subscription the move is made on; null for a tenant another source feeds. */
  subscription_id: string | null
  /** The subscription's state, or the entitlement status, as it was found. */
  state: string
  suspension_reason: SuspensionReason | null
}

/** A suspension or resumption that cannot be made: `code` for a caller that answers in codes, the message for the host operator. */
export class SuspensionRefused extends Error {
  constructor(readonly code: 'not_found' | 'tenant_hosted_elsewhere' | 'tenant_retiring' | 'workspace_not_suspendable' | 'workspace_not_suspended', message: string = code) { super(message) }
}
const NOT_MOVABLE = { suspend: 'workspace_not_suspendable', resume: 'workspace_not_suspended' } as const

/** The tenant's hosting lane and the source that feeds it (a tenant without an entitlement state row is billing's). An unknown tenant is refused. */
export async function fedTenant(pool: Pick<Pool, 'query'>, tenantId: string): Promise<{ hosting_model: string; source: TenantSource }> {
  const tenant = (await pool.query("SELECT t.hosting_model,COALESCE(e.source,'billing') AS source FROM tenants t LEFT JOIN entitlement_state e ON e.control_tenant_id=t.id WHERE t.id=$1", [tenantId])).rows[0]
  if (!tenant) throw new SuspensionRefused('not_found', 'tenant not found')
  return tenant
}

/** The tenant as `fedTenant` reads it, refused unless it is on the shared runtime: only there is a status the control plane delivers. */
async function movableTenant(pool: Pick<Pool, 'query'>, tenantId: string) {
  const tenant = await fedTenant(pool, tenantId)
  if (!onSharedRuntime(tenant.hosting_model)) throw new SuspensionRefused('tenant_hosted_elsewhere')
  return tenant
}

/**
 * The vendor's suspension of a tenant and its end, for the host CLI and the platform API alike: the full lockout, which a payment or a
 * source's own status never lifts. A tenant billing feeds has its subscription moved; a tenant another source feeds has none, so its
 * entitlement status is moved.
 */
export async function moveVendorSuspension(pool: Pool, request: SuspensionRequest): Promise<SuspensionOutcome> {
  const tenant = await movableTenant(pool, request.tenant_id)
  return tenant.source === 'billing' ? moveSubscription(pool, request) : moveEntitlement(pool, request)
}

/** What the subscription functions refuse when another writer moved the tenant after it was read here. */
const SUBSCRIPTION_MOVED = ['subscription_not_suspendable', 'subscription_not_suspended']
const LOST_RACES = [...SUBSCRIPTION_MOVED, 'entitlement_source_refused']

/** The tenant's latest subscription as it stands now, and whether it already stands where the move would put it. */
async function subscriptionFor(pool: Pool, tenantId: string, move: Move) {
  const row = (await pool.query('SELECT id,state,manual_suspension FROM subscriptions WHERE tenant_id=$1 ORDER BY created_at DESC, id DESC LIMIT 1', [tenantId])).rows[0] as { id: string; state: string; manual_suspension: boolean } | undefined
  if (!row) return undefined
  const suspended = row.state === 'suspended'
  return {
    there: move === 'suspend' ? suspended && row.manual_suspension : !suspended,
    found: { source: 'billing' as const, subscription_id: row.id, state: row.state, suspension_reason: suspended ? row.manual_suspension ? 'vendor' as const : 'non_payment' as const : null },
  }
}

async function moveSubscription(pool: Pool, { tenant_id, move, reason, actor, dry_run }: SuspensionRequest): Promise<SuspensionOutcome> {
  const subscription = await subscriptionFor(pool, tenant_id, move)
  if (!subscription) throw new SuspensionRefused(NOT_MOVABLE[move], 'tenant has no subscription; suspension is not available for it')
  const { there, found } = subscription
  if (there) return { ...found, result: 'unchanged' }
  if (move === 'suspend' && !SUSPENDABLE.includes(found.state)) throw new SuspensionRefused('workspace_not_suspendable', `subscription is ${found.state}; it cannot be suspended`)
  try {
    await assertSubscriptionNotRetiring(pool, found.subscription_id)
    if (dry_run) return { ...found, result: 'would_change' }
    await (move === 'suspend' ? suspendSubscription : resumeSubscription)(pool, { subscription_id: found.subscription_id, reason, actor })
  } catch (error) {
    const message = error instanceof Error ? error.message : ''
    if (message === 'tenant_retiring') throw new SuspensionRefused('tenant_retiring')
    // A repeat of the same move that lost the race to it changed nothing and is answered as one.
    if (SUBSCRIPTION_MOVED.includes(message)) {
      const now = await subscriptionFor(pool, tenant_id, move)
      if (now?.there) return { ...now.found, result: 'unchanged' }
    }
    if (LOST_RACES.includes(message)) throw new SuspensionRefused(NOT_MOVABLE[move], message)
    throw error
  }
  return { ...found, result: 'changed' }
}

type EntitlementStatus = { source: TenantSource; status: 'active' | 'suspended' | 'ended'; suspension_reason: SuspensionReason | null }

/** The status row of a tenant a source other than billing feeds, locked. Refuses a tenant without one, a tenant handed over to another host and a workspace being deleted. */
async function lockedStatus(client: PoolClient, { tenant_id, move }: SuspensionRequest): Promise<EntitlementStatus> {
  const status = (await client.query('SELECT source,status,suspension_reason FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenant_id])).rows[0] as EntitlementStatus | undefined
  if (!status) throw new SuspensionRefused(NOT_MOVABLE[move], 'no entitlement state')
  // `tenant-hosting` holds this row to its commit, so a hand-over that landed after the first check is seen here.
  await movableTenant(client, tenant_id)
  if (await isTenantRetiring(client, tenant_id)) throw new SuspensionRefused('tenant_retiring')
  return status
}

/** The status and its audit row in one transaction. A non-payment suspension is the source's: the vendor neither takes it over nor lifts it. */
async function moveEntitlement(pool: Pool, request: SuspensionRequest): Promise<SuspensionOutcome> {
  const { tenant_id, move, reason, actor, dry_run } = request
  return transaction(pool, async client => {
    const { source, status, suspension_reason } = await lockedStatus(client, request)
    const found = { source, subscription_id: null, state: status, suspension_reason }
    if (status === 'ended') throw new SuspensionRefused(NOT_MOVABLE[move], `tenant is ended; it cannot be ${move === 'suspend' ? 'suspended' : 'resumed'}`)
    const byVendor = status === 'suspended' && suspension_reason === 'vendor'
    if (move === 'suspend' ? byVendor : !byVendor) return { ...found, result: 'unchanged' }
    if (move === 'suspend' && status === 'suspended') throw new SuspensionRefused('workspace_not_suspendable', `tenant is suspended for ${suspension_reason}; a vendor suspension applies to an active tenant`)
    if (dry_run) return { ...found, result: 'would_change' }
    if (!await setVendorSuspension(client, tenant_id, move === 'suspend')) throw new SuspensionRefused(NOT_MOVABLE[move], 'tenant status changed meanwhile; run the command again')
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), actor, move === 'suspend' ? 'tenant.vendor_suspended' : 'tenant.vendor_resumed', tenant_id, reason, JSON.stringify({ source })])
    return { ...found, result: 'changed' }
  })
}
