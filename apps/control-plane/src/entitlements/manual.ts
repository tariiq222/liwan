import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { MAX_ENTITLEMENT_LIMIT, MAX_USERS, type CatalogRelease } from '@liwan/commercial-contracts'
import { CommercialError, compileEntitlements, DERIVED_LIMIT_KEYS, isSellable, limitScopes } from '@liwan/commercial-contracts/server'
import { parkBillingSubscription } from '../billing-source/handover.js'
import { deliveredEntitlement, inJobKeyOrder } from '../commercial/ai-ledger.js'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import { holdsFreeBaseLockSql } from '../commercial/free-base.js'
import { OPEN_DELETION_STATES } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { enqueueReleaseDelivery } from './delivery.js'
import { sourceOf, switchSource, type TenantSource } from './source.js'
import { appliedRevision, bumpCoverageRevision, customerOfTenant, insertRelease, releaseOf, revokeUnapplied, type ReleaseEntitlement } from './store.js'

export type ManualGrantInput = {
  tenantId: string
  /** `all`: every application the latest release sells; or the ids of the applications to grant. */
  apps: 'all' | string[]
  /** The source the tenant is fed by today, named by the operator: a tenant of another source changes hands only on this word. */
  replaces: Exclude<TenantSource, 'manual'> | undefined
  actor: string
  reason: string
  dryRun: boolean
}
export type ManualGrantResult =
  | { outcome: 'granted' | 'would_grant'; digest: string; apps: string[]; replaced: Exclude<TenantSource, 'manual'> | null }
  | { outcome: 'already_granted' | 'already_queued'; digest: string }

type Plan = { binding: Record<string, any>; customerId: string | undefined; entitlement: ReleaseEntitlement; apps: string[]; source: TenantSource; status: string }

/** The applications to compile: every one the release sells, or the named ones, which must exist and be sellable. */
function chosenApps(release: CatalogRelease, apps: ManualGrantInput['apps']): string[] {
  const sellable = release.applications.filter(isSellable).map(app => app.id).sort()
  if (apps === 'all') return sellable
  const unknown = apps.filter(id => !sellable.includes(id))
  if (unknown.length) throw new Error(`unknown application id ${unknown.join(', ')}; valid ids: ${sellable.join(', ')}`)
  return [...new Set(apps)].sort()
}

/**
 * The entitlement of an internal workspace: the chosen applications, every platform limit open (null), the extra branches
 * unlimited, and the users and storage at the most the compiler accepts (it caps users at MAX_USERS), compiled by the commercial compiler
 * against the latest published catalog release. A `CommercialError` means the release refuses the choice (a dependency or a conflict).
 */
async function compileInternal(client: PoolClient, apps: ManualGrantInput['apps']): Promise<{ entitlement: ReleaseEntitlement; apps: string[] }> {
  const release = await latestPublishedRelease(client)
  if (!release) throw new Error('no published catalog release')
  const chosen = chosenApps(release, apps)
  const open = Object.fromEntries([...limitScopes(release, chosen).platformKeys].filter(key => !DERIVED_LIMIT_KEYS.has(key)).map(key => [key, null]))
  try {
    const compiled = compileEntitlements({ release, apps: chosen, quantities: { users: MAX_USERS, storage_mb: MAX_ENTITLEMENT_LIMIT, extra_branches: null }, limits: open })
    return { entitlement: { modules: compiled.modules, features: compiled.features, digest: compiled.digest, compiler_version: compiled.compiler_version }, apps: chosen }
  } catch (error) {
    if (error instanceof CommercialError) throw new Error(`the catalog refuses this choice of applications: ${error.code}`)
    throw error
  }
}

/**
 * Billing hands a tenant over only when nothing of its own is unsettled: an active subscription with no trial, change or
 * cancellation pending, no free-base lock, and no order that is unapplied or awaits payment or a refund.
 */
async function assertBillingSettled(client: PoolClient, tenantId: string): Promise<void> {
  const subscription = (await client.query('SELECT * FROM subscriptions WHERE tenant_id=$1 FOR SHARE', [tenantId])).rows[0]
  if (!subscription) return
  const settled = subscription.state === 'active' && !subscription.manual_suspension && !subscription.cancel_requested_at
    && !subscription.target_revision_id && !subscription.trial_ends_at
  if (!settled) throw new Error(`the billing subscription is not settled (${subscription.state}); settle or end it before a manual grant replaces billing`)
  if ((await client.query(`SELECT ${holdsFreeBaseLockSql('s')} AS locked FROM subscriptions s WHERE s.id=$1`, [subscription.id])).rows[0].locked)
    throw new Error('the billing subscription has a free-base lock open; settle it before a manual grant replaces billing')
  const open = await client.query(`SELECT 1 FROM orders WHERE subscription_id=$1 AND NOT cancelled
    AND (fulfillment_state<>'applied' OR payment_state IN ('awaiting_payment','refund_pending')) FOR SHARE`, [subscription.id])
  if (open.rowCount) throw new Error('the billing subscription has an order that is not settled; settle it before a manual grant replaces billing')
}

/** The state of the newest non-AI reconfigure job of the tenant that is queued, running or waiting for the operator, or undefined. */
async function deliveryInFlight(client: PoolClient, tenantId: string): Promise<{ state: string; releaseId: string } | undefined> {
  const job = (await client.query(`SELECT state,payload#>>'{authority,order_id}' AS release_id FROM shared_jobs WHERE control_tenant_id=$1
    AND payload->>'operation'='reconfigure' AND COALESCE(payload#>>'{authority,ai_push}','false')='false'
    AND state IN ('queued','running','needs_intervention') ORDER BY created_at DESC,id DESC LIMIT 1`, [tenantId])).rows[0]
  return job && { state: job.state, releaseId: job.release_id }
}

/**
 * Everything a grant checks, in the lock order of the writers that share these rows (README section 7 of the billing source:
 * the source's subscription, the customer, billing's subscription and orders, the tenant's releases, its state row), and a
 * refusal before anything is written. Returns the plan, or the outcome when the tenant already has the grant.
 */
async function prepare(client: PoolClient, input: ManualGrantInput): Promise<Plan | ManualGrantResult> {
  const { tenantId } = input
  if (!(await client.query('SELECT 1 FROM tenants WHERE id=$1', [tenantId])).rowCount) throw new Error('tenant not found')
  const source = await sourceOf(client, tenantId)
  if (!source) throw new Error('tenant has no entitlement state: it was never provisioned, and provisioning is not done by this command')
  if (source === 'manual' ? input.replaces : input.replaces !== source)
    throw new Error(source === 'manual' ? `--replaces ${input.replaces} given, but the tenant is already fed by manual`
      : `the tenant is fed by ${source}; pass --replaces ${source} to replace it${input.replaces ? ` (got --replaces ${input.replaces})` : ''}`)
  await client.query('SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])
  const customerId = await customerOfTenant(client, tenantId)
  if (customerId) {
    await client.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE', [customerId])
    if ((await client.query('SELECT 1 FROM tenant_deletion_requests WHERE customer_id=$1 AND state=ANY($2::text[])', [customerId, OPEN_DELETION_STATES])).rowCount)
      throw new Error('the workspace has an open deletion request')
  }
  await client.query('SELECT 1 FROM subscriptions WHERE tenant_id=$1 FOR UPDATE', [tenantId])
  if (source === 'billing') await assertBillingSettled(client, tenantId)
  await client.query('SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND applied_at IS NULL FOR UPDATE', [tenantId])
  const state = (await client.query('SELECT source,status,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0]
  if (state.source !== source) throw new Error('the tenant changed source while the command ran; run it again')
  if (state.status === 'ended') throw new Error('the tenant has ended; nothing can be granted to it')
  const binding = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true AND NOT retired', [tenantId])).rows[0]
  if (!binding) throw new Error('the tenant has no enabled workspace binding to deliver to')
  const { entitlement, apps } = await compileInternal(client, input.apps)
  const applied = state.applied_release_id ? await releaseOf(client, state.applied_release_id) : undefined
  if (source === 'manual' && applied?.source === 'manual' && applied.entitlement.digest === entitlement.digest) return { outcome: 'already_granted', digest: entitlement.digest }
  if (source === 'manual') {
    const flight = await deliveryInFlight(client, tenantId)
    if (flight) {
      const queued = await releaseOf(client, flight.releaseId)
      if (queued?.source === 'manual' && queued.entitlement.digest === entitlement.digest && queued.authorized && flight.state !== 'needs_intervention') return { outcome: 'already_queued', digest: entitlement.digest }
      throw new Error(`a delivery to this tenant is ${flight.state}; finish or cancel it first (operation-retry, operation-cancel)`)
    }
  }
  return { binding, customerId, entitlement, apps, source, status: state.status }
}

/**
 * Grants the tenant an entitlement with no end: the chosen applications, no expiry push, no renewal, delivered as a release
 * of the team's own source. A tenant of billing or the billing source changes hands only when the operator names it
 * (`replaces`): billing's renewal is parked as the billing source's hand-over parks it, and the switch is audited. One
 * transaction, one audit row; a second run with the same grant writes nothing.
 */
export async function grantPermanentEntitlement(pool: Pool, input: ManualGrantInput): Promise<ManualGrantResult> {
  return transaction(pool, async client => {
    const plan = await prepare(client, input)
    if ('outcome' in plan) return plan
    const replaced = plan.source === 'manual' ? null : plan.source
    if (input.dryRun) return { outcome: 'would_grant', digest: plan.entitlement.digest, apps: plan.apps, replaced }
    const { tenantId, actor, reason } = input
    if (replaced) {
      if (replaced === 'billing') await parkBillingSubscription(client, tenantId)
      await switchSource(client, { tenantId, to: 'manual', actor, reason })
    }
    await revokeUnapplied(client, tenantId, 'manual')
    const releaseId = randomUUID(), revisionId = randomUUID()
    await insertRelease(client, { id: releaseId, tenantId, source: 'manual', revisionId, entitlement: plan.entitlement })
    const coverageRevision = await bumpCoverageRevision(client, tenantId)
    await enqueueReleaseDelivery(client, {
      tenantId, releaseId, revisionId, previousRevisionId: await appliedRevision(client, tenantId), binding: plan.binding, coverageRevision,
      entitlement: plan.customerId ? await deliveredEntitlement(client, plan.customerId, plan.entitlement) : inJobKeyOrder(plan.entitlement),
    })
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), actor, 'entitlement.manual_granted', tenantId, reason, JSON.stringify({ apps: plan.apps, digest: plan.entitlement.digest, replaced, release_id: releaseId })])
    return { outcome: 'granted', digest: plan.entitlement.digest, apps: plan.apps, replaced }
  })
}
