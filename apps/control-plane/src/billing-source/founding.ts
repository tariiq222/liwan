import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { Config } from '../config.js'
import { transaction } from '../db.js'
import { declareWriter } from '../entitlements/source.js'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { logCode } from '../log-text.js'
import { commercialEnrollmentActor } from '../shared/commercial-enrollment-authority.js'
import type { SupportAccount } from '../shared/founding-payload.js'
import { generatedWorkspaceSlug, publishOnboarding, requireOnboardingAuthority, reserveOnboarding } from '../shared/onboarding.js'
import { loadSharedRuntimeConfig } from '../shared/runtime-config.js'
import type { SourceClient } from './client.js'
import { fetchFoundingLogo, type FoundingLogoResult } from './founding-logo.js'
import { decideFounding, FOUNDING_TIER, foundingUnderWay, mayBeReserved, noteFoundingSkipped, recordFoundingSwitch } from './founding-state.js'
import { bindSubscription } from './handover.js'

// The founding job (README section 16): the evaluation decided which subscriptions may create their workspace (`hold='founding'`); this
// carries one out. The logo is fetched first, outside any transaction; then one transaction reserves everything, so a stop leaves nothing or
// all of it; then the registry binding and the provision job follow from the stored rows, as often as it takes.

const SOURCE = 'billing_source'
const CANDIDATES = 20
/** Held to the end of a reservation: two workers never reserve side by side, so one founding is under way at a time. */
const RESERVE_LOCK = 'billing-source-founding'
const ERROR_CODE = /^[a-z0-9_]{1,60}$/

type Log = (message: string) => void
export type FoundingDeps = { client: Pick<SourceClient, 'getLogo'>; config: Config; signal?: AbortSignal; log: Log }
type Candidate = { id: string; revision: number; snapshot: SubscriptionSnapshot }

/** What a failure is called in a log: our own code, or the class of any other error, whose text may quote the customer's data. */
const failureCode = (error: unknown): string => error instanceof Error && ERROR_CODE.test(error.message) ? error.message : logCode(error)

/** The subscriptions the evaluation cleared, longest waiting first. Its verdict is asked again under the locks. */
async function candidates(pool: Pool): Promise<Candidate[]> {
  return (await pool.query(`SELECT subscription_id::text AS id,revision,snapshot FROM billing_source_subscriptions
    WHERE hold='founding' AND control_tenant_id IS NULL AND founding_mode<>'by_hand' AND status IN ('founding','active') AND pull_seen_revision>=revision
    ORDER BY held_since,subscription_id LIMIT $1`, [CANDIDATES])).rows
}

/** Every subscription of the same Liwan customer, in id order: the first lock of this writer's order, over the rows a pack credit takes too. */
async function lockCustomerSubscriptions(client: PoolClient, { customer }: SubscriptionSnapshot): Promise<void> {
  await client.query("SELECT 1 FROM billing_source_subscriptions WHERE customer_ref=$1 OR snapshot#>>'{customer,id}'=$2 ORDER BY subscription_id FOR UPDATE",
    [customer.external_ref, String(customer.id)])
}

type Reservation = { config: Config; domainSuffix: string; team: SupportAccount; candidate: Candidate; logo: FoundingLogoResult }

/**
 * The whole reservation in one transaction, in the lock order of README section 7: the subscriptions, the customer, the catalog, the address,
 * the tenant and its onboarding with the frozen payload, the entitlement state, then the authority the build runs under. False when the row
 * is no longer the one that was read, or something holds it: the next evaluation says which.
 */
async function reserve(client: PoolClient, { config, domainSuffix, team, candidate, logo }: Reservation): Promise<boolean> {
  const { locked } = (await client.query('SELECT pg_try_advisory_xact_lock(hashtextextended($1,0)) AS locked', [RESERVE_LOCK])).rows[0]
  if (!locked || await foundingUnderWay(client)) return false
  await lockCustomerSubscriptions(client, candidate.snapshot)
  const row = (await client.query(`SELECT subscription_id::text,revision,pull_seen_revision,founding_mode,snapshot,control_tenant_id FROM billing_source_subscriptions
    WHERE subscription_id=$1 FOR UPDATE`, [candidate.id])).rows[0]
  if (!row || row.control_tenant_id || row.revision !== candidate.revision || !mayBeReserved(row)) return false
  const founding = await decideFounding(client, row, team)
  if ('held' in founding) return false
  const { input, payload, dropped, catalogVersion } = founding
  const tenantId = randomUUID()
  const customerId = randomUUID()
  const actor = commercialEnrollmentActor(config, tenantId)
  await client.query('INSERT INTO customers(id,name,admin_name,admin_login,enrollment_request_id) VALUES($1,$2,$3,$4,$5)', [customerId, input.name, input.admin_name, input.admin_login, tenantId])
  await reserveOnboarding(client, {
    runtime: { domainSuffix }, actor,
    input: { ...input, slug: input.slug ?? generatedWorkspaceSlug(tenantId), request_id: tenantId, catalog_version: catalogVersion, catalog_tier: FOUNDING_TIER },
    founding: logo.state === 'fetched' ? { ...payload, logo: logo.logo } : payload,
  })
  await client.query('UPDATE customers SET tenant_id=$2 WHERE id=$1', [customerId, tenantId])
  await bindSubscription(client, { subscriptionId: candidate.id, tenantId })
  // Billing creates the state of its own tenants; this one never has a subscription there.
  await declareWriter(client, SOURCE)
  await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [tenantId, SOURCE])
  await requireOnboardingAuthority(client, actor)
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), SOURCE, 'tenant.billing_source_founding_reserved', tenantId, input.reason, JSON.stringify({ subscription_id: candidate.id, mode: row.founding_mode })])
  await noteFoundingSkipped(client, candidate.id, [...dropped, ...(logo.state === 'skipped' ? ['logo'] : [])])
  return true
}

/** Reserves the first candidate that can be, when no other founding is under way. One that fails is logged by its code and the next is tried. */
async function reserveNext(pool: Pool, team: SupportAccount, { client: source, config, signal, log }: FoundingDeps): Promise<void> {
  if (await foundingUnderWay(pool)) return
  const waiting = await candidates(pool)
  if (!waiting.length) return
  if (!config.sharedRuntimeConfigPath) throw new Error('shared_adapter_unavailable')
  const { domainSuffix } = loadSharedRuntimeConfig(config.sharedRuntimeConfigPath)
  for (const candidate of waiting) {
    if (signal?.aborted) return
    try {
      const logo = await fetchFoundingLogo(source, candidate.snapshot)
      // A stop reads as a skipped logo, and a stopping worker starts nothing: the next one fetches it again.
      if (signal?.aborted) return
      if (logo.state === 'skipped') log(`billing source founding of subscription ${candidate.id}: logo skipped (${logo.reason})`)
      if (await transaction(pool, client => reserve(client, { config, domainSuffix, team, candidate, logo }))) return
    } catch (error) {
      log(`billing source founding of subscription ${candidate.id} failed: ${failureCode(error)}`)
    }
  }
}

/** Publishes and queues every reservation that has no job yet, from its stored rows: the one just made, or one a stop left behind. One that
 * fails is logged by its code and the others go on. */
async function publishReserved(pool: Pool, { config, signal, log }: FoundingDeps): Promise<void> {
  const reserved = (await pool.query(`SELECT o.request_id::text AS id FROM shared_onboardings o JOIN billing_source_subscriptions s ON s.control_tenant_id=o.control_tenant_id
    WHERE o.founding_sha256 IS NOT NULL AND o.stage='reserved' AND o.job_id IS NULL ORDER BY o.created_at`)).rows as { id: string }[]
  for (const { id } of reserved) {
    if (signal?.aborted) return
    try {
      const { job_id } = await publishOnboarding(pool, config, commercialEnrollmentActor(config, id), id)
      if (!job_id) log(`billing source founding of workspace ${id} is not queued yet`)
    } catch (error) {
      log(`billing source founding of workspace ${id} is not queued: ${failureCode(error)}`)
    }
  }
}

/** One pass: records whether founding is on, reserves at most one workspace while it is, and carries on every reservation, also after it was switched off. */
export async function runFoundingPass(pool: Pool, deps: FoundingDeps): Promise<void> {
  const { founding } = deps.config
  await recordFoundingSwitch(pool, founding !== undefined)
  if (founding) await reserveNext(pool, founding.supportAccount, deps)
  await publishReserved(pool, deps)
}
