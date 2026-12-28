import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { canonicalJson, MAX_ENTITLEMENT_LIMIT, MAX_USERS, type CatalogRelease } from '@liwan/commercial-contracts'
import { CommercialError, compileEntitlements, DERIVED_LIMIT_KEYS, isSellable, limitScopes } from '@liwan/commercial-contracts/server'
import { disableAutoRenew } from '../commercial/auto-renew.js'
import { assertBillingSettled, parkBillingSubscription } from '../commercial/billing-handover.js'
import { deliveredEntitlement, inJobKeyOrder } from '../commercial/ai-ledger.js'
import { latestPublishedRelease } from '../commercial/catalog-releases.js'
import { endTrialInPlace } from '../commercial/trial-expiry.js'
import { OPEN_DELETION_STATES } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { enqueueReleaseDelivery } from './delivery.js'
import { writeSourceStatus } from './lifecycle.js'
import { sourceOf, switchSource, type TenantSource } from './source.js'
import { appliedRevision, bumpCoverageRevision, customerOfTenant, insertRelease, releaseOf, revokeUnapplied, type ReleaseEntitlement } from './store.js'

export type ManualGrantInput = {
  tenantId: string
  /** `all`: every application the latest release sells; or the ids to grant, sold or not, where `all` stands for the sold ones. */
  apps: 'all' | string[]
  /** The source the tenant is fed by today, named by the operator: a tenant of another source changes hands only on this word. */
  replaces: Exclude<TenantSource, 'manual'> | undefined
  actor: string
  reason: string
  dryRun: boolean
}
export type ManualGrantResult =
  | { outcome: 'granted' | 'would_grant'; digest: string; apps: string[]; replaced: Exclude<TenantSource, 'manual'> | null
      /** The end date of the trial the grant ended, or null; whether it stopped a renewal billing had ahead, turned automatic renewal by saved card off, and lifted the read-only state for non-payment. */
      endedTrial: Date | null; stoppedRenewal: boolean; stoppedAutoRenew: boolean; liftedNonPayment: boolean }
  | { outcome: 'already_granted' | 'already_queued'; digest: string }

/**
 * `liftNonPayment`: the tenant is read-only for non-payment of the source being replaced, which the manual source ends with its grant.
 * `billing`: billing's settled subscription when it is the source being replaced and has one.
 */
type Plan = { binding: Record<string, any>; customerId: string | undefined; entitlement: ReleaseEntitlement; apps: string[]; source: TenantSource; liftNonPayment: boolean; billing: Record<string, any> | undefined }

/** A dry run does every write of the real run and then rolls the transaction back; this carries its result out of it. */
class DryRun extends Error {
  constructor(readonly result: ManualGrantResult) { super('dry run: rolled back') }
}

/** The applications to compile: every one the release sells (`all`), and the named ones, which it must install as selectable, sold or not. */
function chosenApps(release: CatalogRelease, apps: ManualGrantInput['apps']): string[] {
  const sold = release.applications.filter(isSellable).map(app => app.id)
  const valid = release.applications.filter(app => app.selectable).map(app => app.id).sort()
  const named = apps === 'all' ? ['all'] : apps
  const unknown = named.filter(id => id !== 'all' && !valid.includes(id))
  if (unknown.length) throw new Error(`unknown application id ${unknown.join(', ')}; valid ids: ${valid.join(', ')}`)
  return [...new Set(named.flatMap(id => id === 'all' ? sold : [id]))].sort()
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
    const compiled = compileEntitlements({ release, apps: chosen, quantities: { users: MAX_USERS, storage_mb: MAX_ENTITLEMENT_LIMIT, extra_branches: null }, limits: open, unsold: true })
    return { entitlement: { modules: compiled.modules, features: compiled.features, digest: compiled.digest, compiler_version: compiled.compiler_version }, apps: chosen }
  } catch (error) {
    if (error instanceof CommercialError) throw new Error(`the catalog refuses this choice of applications: ${error.code}`)
    throw error
  }
}

/**
 * Whether two entitlements are the same grant: the modules, every feature and limit, and the version of the compiler that wrote them. Not
 * the digest: it also covers the id of the catalog release, which every control database draws at random, so the same grant on a
 * workspace adopted from another control database has another digest.
 */
function sameGrant(a: ReleaseEntitlement, b: ReleaseEntitlement): boolean {
  const granted = ({ modules, features, compiler_version }: ReleaseEntitlement) => canonicalJson({ modules, features, compiler_version })
  return granted(a) === granted(b)
}

/** The source the tenant's latest switch replaced, or undefined when its source never changed. */
async function lastReplaced(client: PoolClient, tenantId: string): Promise<TenantSource | undefined> {
  return (await client.query('SELECT from_source FROM entitlement_source_switches WHERE control_tenant_id=$1 ORDER BY created_at DESC,id DESC LIMIT 1', [tenantId])).rows[0]?.from_source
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
  // The same command again: the replacement it names is the one that already made the tenant manual.
  if (source === 'manual' ? input.replaces && input.replaces !== await lastReplaced(client, tenantId) : input.replaces !== source)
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
  const billing = source === 'billing' ? await assertBillingSettled(client, tenantId, { moneyAllowed: true, trialEnds: true }) : undefined
  await client.query('SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND applied_at IS NULL FOR UPDATE', [tenantId])
  const state = (await client.query('SELECT source,status,suspension_reason,applied_release_id FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0]
  if (state.source !== source) throw new Error('the tenant changed source while the command ran; run it again')
  if (state.status === 'ended') throw new Error('the tenant has ended; nothing can be granted to it')
  const binding = (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true AND NOT retired', [tenantId])).rows[0]
  if (!binding) throw new Error('the tenant has no enabled workspace binding to deliver to')
  const { entitlement, apps } = await compileInternal(client, input.apps)
  if (source === 'manual') {
    const flight = await deliveryInFlight(client, tenantId)
    if (flight) {
      const queued = await releaseOf(client, flight.releaseId)
      if (queued?.source === 'manual' && sameGrant(queued.entitlement, entitlement) && queued.authorized && flight.state !== 'needs_intervention') return { outcome: 'already_queued', digest: queued.entitlement.digest }
      throw new Error(`a delivery to this tenant is ${flight.state}; wait for its worker; a quarantined ordinary manual grant can be retried with entitlement-reconfigure-retry`)
    }
    // Granted already only when nothing authorized waits behind it: an unapplied release left by a failed delivery is replaced by this grant.
    const unapplied = await client.query("SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND source='manual' AND authorized AND applied_at IS NULL", [tenantId])
    const applied = state.applied_release_id ? await releaseOf(client, state.applied_release_id) : undefined
    if (!unapplied.rowCount && applied?.source === 'manual' && sameGrant(applied.entitlement, entitlement)) return { outcome: 'already_granted', digest: applied.entitlement.digest }
  }
  return { binding, customerId, entitlement, apps, source, liftNonPayment: state.status === 'suspended' && state.suspension_reason === 'non_payment', billing }
}

/**
 * Grants the tenant an entitlement with no end: the chosen applications, no expiry push, no renewal, delivered as a release
 * of the team's own source. A tenant of billing or the billing source changes hands only when the operator names it
 * (`replaces`): a running trial ends in place, automatic renewal by saved card is turned off (its own
 * audit row), billing's renewal is parked as the billing source's hand-over parks it, the switch is audited, and a
 * read-only state for non-payment of the old source is lifted (a vendor suspension stays until `resume`). One transaction,
 * one audit row of its own; a second run with the same grant writes nothing. A dry run does the same writes and rolls them back.
 */
export async function grantPermanentEntitlement(pool: Pool, input: ManualGrantInput): Promise<ManualGrantResult> {
  try {
    return await transaction(pool, async client => {
      const plan = await prepare(client, input)
      if ('outcome' in plan) return plan
      const { tenantId, actor, reason } = input
      const replaced = plan.source === 'manual' ? null : plan.source
      const lifted = replaced !== null && plan.liftNonPayment
      let endedTrial: Date | null = null, stoppedAutoRenew = false
      if (replaced) {
        if (replaced === 'billing') {
          endedTrial = await endTrialInPlace(client, tenantId)
          // Billing's card-expiry notice reads the switch alone, and nothing is charged any more.
          if (plan.billing) stoppedAutoRenew = await disableAutoRenew(client, plan.billing.id, { actor, reason })
          await parkBillingSubscription(client, tenantId)
        }
        await switchSource(client, { tenantId, to: 'manual', actor, reason })
        if (lifted) await writeSourceStatus(client, 'manual', tenantId, { status: 'active' })
      }
      await revokeUnapplied(client, tenantId, 'manual')
      const releaseId = randomUUID(), revisionId = randomUUID()
      await insertRelease(client, { id: releaseId, tenantId, source: 'manual', revisionId, entitlement: plan.entitlement })
      const coverageRevision = await bumpCoverageRevision(client, tenantId)
      await enqueueReleaseDelivery(client, {
        tenantId, releaseId, revisionId, previousRevisionId: await appliedRevision(client, tenantId), binding: plan.binding, coverageRevision,
        entitlement: plan.customerId ? await deliveredEntitlement(client, plan.customerId, plan.entitlement) : inJobKeyOrder(plan.entitlement),
      })
      const metadata = { apps: plan.apps, digest: plan.entitlement.digest, replaced, release_id: releaseId, ...(lifted ? { lifted_non_payment: true } : {}),
        ...(endedTrial ? { ended_trial_ends_at: endedTrial.toISOString() } : {}) }
      await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
        [randomUUID(), actor, 'entitlement.manual_granted', tenantId, reason, JSON.stringify(metadata)])
      const result: ManualGrantResult = { outcome: input.dryRun ? 'would_grant' : 'granted', digest: plan.entitlement.digest, apps: plan.apps, replaced,
        endedTrial, stoppedRenewal: Boolean(plan.billing?.renewal_at), stoppedAutoRenew, liftedNonPayment: lifted }
      if (input.dryRun) throw new DryRun(result)
      return result
    })
  } catch (error) {
    if (error instanceof DryRun) return error.result
    throw error
  }
}
