import type { PoolClient } from 'pg'
import type { PLATFORM_SUBSCRIPTION_HOLDS } from '@liwan/commercial-contracts/platform/read'
import { CommercialError, LimitChoiceError, ModuleChoiceError } from '@liwan/commercial-contracts/server'
import { writeSourceStatus } from '../entitlements/lifecycle.js'
import { newestRelease, releaseOf, type Release, type ReleaseEntitlement } from '../entitlements/store.js'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { foundedStageOf, type OnboardingStage } from '../shared/onboarding.js'
import { endActivation, liveManualActivation, recordAutomaticActivation } from './activation-records.js'
import { decideFounding, foundingDrift, foundingEnabled, mayBeFounded, type FoundingContext, type FoundingMode } from './founding-state.js'
import { openIssue, resolveIssue } from './issues.js'
import { activationLapsed, restrictiveConfirmed, wantedLifecycle } from './lifecycle.js'
import { mapLines, mappingFingerprint, packOf, type BillingSourceContext, type BillingSourceMapping, type MappedLines, type Queryable } from './mapping.js'
import { lastPullSuccessStartedAt } from './pull.js'
import { compileRelease } from './release-compiler.js'
import { authorRelease, closeRefusedJobs, deliveryJobState, lastDeliveryError, retireUnapplied, standingDelivery, unappliedReleaseCount, type DeliveryBlock } from './releases.js'
import { reportDelivery, type WritebackReason } from './writeback.js'

const SOURCE = 'billing_source'
/** Waits before a failed delivery of the same release is authored again, by the count of unapplied releases; the last repeats hourly. */
const RETRY_WAIT_MINUTES = [5, 15, 60]
/** Releases authored in a row for the same snapshot revision, mapping and compiled digest (`revision:fingerprint:digest`), none applied, before the source stops authoring more. */
export const MAX_DELIVERY_ATTEMPTS = 5
/** Past the cap, one more release is authored this long after the newest one, so a refusal never becomes "never retried". */
export const CAPPED_RETRY_INTERVAL_MS = 24 * 3_600_000

/** Why a subscription is not (fully) evaluated; null means it is in step with its source. The same list is the CHECK of `hold` (hold-list.test.ts). */
export type Hold = typeof PLATFORM_SUBSCRIPTION_HOLDS[number]
/** The holds of founding that have an issue of their own name: it closes when the hold does. */
const FOUNDING_ISSUE_HOLDS = ['founding_held', 'founding_failed'] as const

type SubscriptionRow = { subscription_id: string; revision: number; pull_seen_revision: number | null; delivery_attempts: number; delivery_attempts_key: string | null; snapshot: SubscriptionSnapshot; stored_at: Date; control_tenant_id: string | null; hold: Hold | null; founding_mode: FoundingMode }
type TenantState = {
  control_tenant_id: string; source: string; status: 'active' | 'suspended' | 'ended'; suspension_reason: 'non_payment' | 'vendor' | null
  applied_release_id: string | null; status_pushed: string | null; suspension_reason_pushed: string | null
}
/** What the lifecycle step leaves: go on to the entitlement, wait for the pull or for Odoo, or stop with the tenant not active. */
type Lifecycle = { kind: 'active' } | { kind: 'waiting'; hold: Hold } | { kind: 'inactive'; hold: Hold | null }

const subjectOf = (row: SubscriptionRow) => `subscription:${row.subscription_id}`

async function lockSubscription(client: PoolClient, subscriptionId: string): Promise<SubscriptionRow> {
  const row = (await client.query(`SELECT subscription_id::text,revision,pull_seen_revision,delivery_attempts,delivery_attempts_key,snapshot,stored_at,control_tenant_id,hold,founding_mode FROM billing_source_subscriptions
    WHERE subscription_id=$1 FOR UPDATE`, [subscriptionId])).rows[0]
  if (!row) throw new Error('billing_source_subscription_missing')
  return row
}

/** The tenant's unapplied release rows, then its state row: the order of the seam (README section 7). Undefined without a state row. */
async function lockTenant(client: PoolClient, tenantId: string): Promise<TenantState | undefined> {
  await client.query('SELECT id FROM entitlement_releases WHERE control_tenant_id=$1 AND applied_at IS NULL ORDER BY id FOR UPDATE', [tenantId])
  return (await client.query(`SELECT control_tenant_id,source,status,suspension_reason,applied_release_id,status_pushed,suspension_reason_pushed
    FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE`, [tenantId])).rows[0]
}

async function recordHold(client: PoolClient, row: SubscriptionRow, hold: Hold | null): Promise<void> {
  await client.query(`UPDATE billing_source_subscriptions SET hold=$2::text,
    held_since=CASE WHEN $2::text IS NULL THEN NULL WHEN hold IS NOT DISTINCT FROM $2::text THEN held_since ELSE now() END,evaluated_at=now()
    WHERE subscription_id=$1`, [row.subscription_id, hold])
  if (!hold || (row.hold === 'compile_refused' && hold !== 'compile_refused')) await resolveIssue(client, 'subscription_held', subjectOf(row))
  for (const kind of FOUNDING_ISSUE_HOLDS) if (row.hold === kind && hold !== kind) await resolveIssue(client, kind, subjectOf(row))
}

/** Before the tenant's first delivery, Liwan hears why it has none yet. */
async function reportPending(client: Queryable, row: SubscriptionRow, state: TenantState, reason: WritebackReason): Promise<void> {
  if (!state.applied_release_id) await reportDelivery(client, { subscriptionId: row.subscription_id, state: 'pending', reason })
}

/** A live manual activation counts while it has not lapsed; one that lapsed through the gate is closed here. */
async function manualActivationCounts(client: Queryable, row: SubscriptionRow, watermark: Date | null, ctx: BillingSourceContext): Promise<boolean> {
  const live = await liveManualActivation(client, row.subscription_id)
  if (!live) return false
  if (!activationLapsed(live.validUntil, row, watermark, ctx.now())) return true
  await endActivation(client, live.id, 'lapsed', SOURCE)
  await openIssue(client, { kind: 'activation_lapsed', subject: subjectOf(row), detail: { valid_until: live.validUntil } })
  return false
}

async function ensureActive(client: Queryable, row: SubscriptionRow, tenantId: string, state: TenantState): Promise<Lifecycle> {
  if (row.snapshot.status !== 'suspended') await resolveIssue(client, 'activation_lapsed', subjectOf(row))
  if (state.status === 'active') return { kind: 'active' }
  if (state.suspension_reason === 'vendor') return { kind: 'inactive', hold: null }
  const changed = await writeSourceStatus(client, SOURCE, tenantId, { status: 'active' })
  if (changed) await recordAutomaticActivation(client, row.subscription_id, row.revision)
  return changed ? { kind: 'active' } : { kind: 'inactive', hold: null }
}

async function suspendTenant(client: Queryable, tenantId: string, state: TenantState, confirmed: boolean): Promise<Lifecycle> {
  if (state.status === 'suspended') return { kind: 'inactive', hold: null }
  if (!confirmed) return { kind: 'waiting', hold: 'awaiting_pull' }
  await writeSourceStatus(client, SOURCE, tenantId, { status: 'suspended', reason: 'non_payment' })
  return { kind: 'inactive', hold: null }
}

/** No delivery is failing, or nobody waits for one any more: the issue goes. */
const resolveDeliveryFailed = (client: Queryable, row: SubscriptionRow) => resolveIssue(client, 'delivery_failed', subjectOf(row))

/** Nobody waits for the delivery of an ended workspace any more. */
async function endedLifecycle(client: Queryable, row: SubscriptionRow): Promise<Lifecycle> {
  await resolveDeliveryFailed(client, row)
  return { kind: 'inactive', hold: null }
}

/** The end in two steps: read-only first, then `ended` once Odoo confirmed the read-only status. A vendor lockout ends directly. */
async function endTenant(client: Queryable, row: SubscriptionRow, tenantId: string, state: TenantState, confirmed: boolean): Promise<Lifecycle> {
  if (!confirmed) return { kind: 'waiting', hold: 'awaiting_pull' }
  const readOnlyConfirmed = state.status_pushed === 'suspended' && state.suspension_reason_pushed === 'non_payment'
  if (state.suspension_reason === 'vendor' || (state.status === 'suspended' && readOnlyConfirmed)) {
    await writeSourceStatus(client, SOURCE, tenantId, { status: 'ended' })
    return endedLifecycle(client, row)
  }
  if (state.status === 'active') await writeSourceStatus(client, SOURCE, tenantId, { status: 'suspended', reason: 'non_payment' })
  return { kind: 'waiting', hold: 'awaiting_status_push' }
}

async function applyLifecycle(client: Queryable, row: SubscriptionRow, tenantId: string, state: TenantState, ctx: BillingSourceContext): Promise<Lifecycle> {
  const watermark = await lastPullSuccessStartedAt(client)
  const wanted = wantedLifecycle(row.snapshot, await manualActivationCounts(client, row, watermark, ctx))
  if (state.status === 'ended') {
    if (wanted !== 'ended') await openIssue(client, { kind: 'ended_reopen_refused', subject: subjectOf(row), detail: { revision: row.revision } })
    return endedLifecycle(client, row)
  }
  const confirmed = restrictiveConfirmed(row)
  if (wanted === 'active') return ensureActive(client, row, tenantId, state)
  return wanted === 'suspended' ? suspendTenant(client, tenantId, state, confirmed) : endTenant(client, row, tenantId, state, confirmed)
}

/** An open `unmapped_code` issue closes once the mapping names its code as something a subscription line may carry. */
async function resolveNamedCodes(client: Queryable, mapping: BillingSourceMapping): Promise<void> {
  const open = (await client.query("SELECT subject FROM billing_source_issues WHERE kind='unmapped_code' AND subject LIKE 'code:%' AND resolved_at IS NULL")).rows
  for (const { subject } of open as { subject: string }[]) {
    if (packOf(mapping, subject.slice('code:'.length)) === 'other') await resolveIssue(client, 'unmapped_code', subject)
  }
}

async function holdUnmapped(client: Queryable, row: SubscriptionRow, state: TenantState, codes: readonly string[]): Promise<Hold> {
  for (const code of codes) await openIssue(client, { kind: 'unmapped_code', subject: `code:${code}`, detail: { subscription: row.subscription_id } })
  await reportPending(client, row, state, 'unmapped_product_code')
  return 'unmapped_code'
}

/** The compiled entitlement, or the hold when the mapping and the catalog disagree or a line's modules or limits are refused. Any other error is not a refusal and propagates. */
async function compileOrHold(client: Queryable, row: SubscriptionRow, tenantId: string, state: TenantState, mapped: MappedLines, applied: Release | undefined, ctx: BillingSourceContext): Promise<ReleaseEntitlement | Hold> {
  try {
    return await compileRelease(client, ctx.mapping, mapped, tenantId, applied?.entitlement)
  } catch (error) {
    if (!(error instanceof CommercialError)) throw error
    const fault = error instanceof ModuleChoiceError || error instanceof LimitChoiceError ? error.fault : {}
    await openIssue(client, { kind: 'subscription_held', subject: subjectOf(row), detail: { hold: 'compile_refused', code: error.code, ...fault } })
    await reportPending(client, row, state, 'configuration_refused')
    return 'compile_refused'
  }
}

/** The team hears that the tenant's delivery failed, with the code of its last failure. */
async function openDeliveryFailed(client: Queryable, row: SubscriptionRow, tenantId: string, count: { releases?: number; attempts?: number } = {}): Promise<void> {
  await openIssue(client, { kind: 'delivery_failed', subject: subjectOf(row), detail: { ...count, code: await lastDeliveryError(client, tenantId) } })
}

/** What holds the delivery back, unchanged. This hold has no alert of its own (delayed-issues.ts), so one that a stopped job causes opens its issue: it is never silent. */
async function heldBack(client: Queryable, row: SubscriptionRow, tenantId: string, block: DeliveryBlock): Promise<DeliveryBlock> {
  if (block === 'delivery_failed') await openDeliveryFailed(client, row, tenantId)
  return block
}

/** A failed delivery of the same release is authored again after 5, 15, then 60 minutes; from the fourth on, hourly with an issue. */
async function retryWaitOver(client: Queryable, row: SubscriptionRow, tenantId: string, state: TenantState, failed: Release, ctx: BillingSourceContext): Promise<boolean> {
  const count = Math.max(1, await unappliedReleaseCount(client, tenantId, state.applied_release_id))
  if (count > RETRY_WAIT_MINUTES.length) await openDeliveryFailed(client, row, tenantId, { releases: count })
  const waitMinutes = RETRY_WAIT_MINUTES[Math.min(count, RETRY_WAIT_MINUTES.length) - 1]!
  return ctx.now().getTime() >= failed.created_at.getTime() + waitMinutes * 60_000
}

const attemptKey = (row: SubscriptionRow, entitlement: ReleaseEntitlement, ctx: BillingSourceContext) =>
  `${row.revision}:${mappingFingerprint(ctx.mapping)}:${entitlement.digest}`

/** The attempts spent on this snapshot revision, mapping and compiled entitlement: a change of any of them starts again from none. */
const attemptsSpent = (row: SubscriptionRow, entitlement: ReleaseEntitlement, ctx: BillingSourceContext) =>
  row.delivery_attempts_key === attemptKey(row, entitlement, ctx) ? row.delivery_attempts : 0

/** Counts the release about to be authored; the count starts again when the revision, the mapping or the compiled entitlement is another one. */
async function countAttempt(client: Queryable, row: SubscriptionRow, entitlement: ReleaseEntitlement, ctx: BillingSourceContext): Promise<void> {
  await client.query(`UPDATE billing_source_subscriptions SET delivery_attempts=$3,delivery_attempts_key=$2 WHERE subscription_id=$1`,
    [row.subscription_id, attemptKey(row, entitlement, ctx), attemptsSpent(row, entitlement, ctx) + 1])
}

/** After the cap: true once the newest release of this source is a day old, so the same refusal is tried once more per day. */
async function cappedRetryDue(client: Queryable, tenantId: string, ctx: BillingSourceContext): Promise<boolean> {
  const newest = await newestRelease(client, tenantId, SOURCE)
  return newest !== undefined && ctx.now().getTime() >= newest.created_at.getTime() + CAPPED_RETRY_INTERVAL_MS
}

async function bindingOf(client: Queryable, tenantId: string): Promise<Record<string, any> | undefined> {
  return (await client.query('SELECT * FROM shared_registry_bindings WHERE control_tenant_id=$1 AND enabled=true AND NOT retired', [tenantId])).rows[0]
}

/** The release the tenant runs, when this source authored it. */
async function appliedRelease(client: Queryable, state: TenantState): Promise<Release | undefined> {
  const applied = state.applied_release_id ? await releaseOf(client, state.applied_release_id) : undefined
  return applied?.source === SOURCE ? applied : undefined
}

/** Decides, from the compiled digest, whether the tenant already has it, is getting it, or needs a fresh release. */
async function deliver(client: PoolClient, row: SubscriptionRow, tenantId: string, state: TenantState, applied: Release | undefined, entitlement: ReleaseEntitlement, ctx: BillingSourceContext): Promise<Hold | null> {
  if (applied?.entitlement.digest === entitlement.digest) {
    const reached = await retireUnapplied(client, tenantId)
    if (reached) return heldBack(client, row, tenantId, reached)
    // The job of a release that is applied can have stopped too: while it stands it holds back the next change, so its issue stays.
    if (!await standingDelivery(client, tenantId)) await resolveDeliveryFailed(client, row)
    await client.query('UPDATE billing_source_subscriptions SET delivery_attempts=0,delivery_attempts_key=NULL WHERE subscription_id=$1', [row.subscription_id])
    return null
  }
  const newest = await newestRelease(client, tenantId, SOURCE)
  const sameDigest = newest && newest.authorized && !newest.applied_at && newest.entitlement.digest === entitlement.digest ? newest : undefined
  const job = sameDigest ? await deliveryJobState(client, tenantId, sameDigest.id) : undefined
  if (job === 'queued' || job === 'running') return 'delivery_in_flight'
  if (job === 'needs_intervention') return 'delivery_failed'
  const blocked = await closeRefusedJobs(client, tenantId)
  if (blocked) return heldBack(client, row, tenantId, blocked)
  // The delivery before this one landed: its failure is over, and one of this change is a new failure.
  if (newest?.applied_at) await resolveDeliveryFailed(client, row)
  // A release the tenant keeps refusing is not authored again and again: after the cap the hold stays, the team is told, and one retry a day goes on.
  if (attemptsSpent(row, entitlement, ctx) >= MAX_DELIVERY_ATTEMPTS) {
    await openDeliveryFailed(client, row, tenantId, { attempts: MAX_DELIVERY_ATTEMPTS })
    if (!await cappedRetryDue(client, tenantId, ctx)) return 'delivery_failed'
  }
  if (sameDigest && !await retryWaitOver(client, row, tenantId, state, sameDigest, ctx)) return 'delivery_failed'
  const binding = await bindingOf(client, tenantId)
  if (!binding) return 'tenant_unavailable'
  await countAttempt(client, row, entitlement, ctx)
  await authorRelease(client, { tenantId, entitlement, binding })
  return 'delivery_in_flight'
}

/** Steps 4 to 8 of README section 6, for a tenant that is active and fed by this source. */
async function evaluateEntitlement(client: PoolClient, row: SubscriptionRow, tenantId: string, state: TenantState, ctx: BillingSourceContext): Promise<Hold | null> {
  const { mapped, unmapped } = mapLines(ctx.mapping, row.snapshot.lines)
  if (unmapped.length) return holdUnmapped(client, row, state, unmapped)
  await resolveNamedCodes(client, ctx.mapping)
  const applied = await appliedRelease(client, state)
  const entitlement = await compileOrHold(client, row, tenantId, state, mapped, applied, ctx)
  if (typeof entitlement === 'string') return entitlement
  return deliver(client, row, tenantId, state, applied, entitlement, ctx)
}

const reportAwaitingWorkspace = (client: Queryable, row: SubscriptionRow) =>
  reportDelivery(client, { subscriptionId: row.subscription_id, state: 'pending', reason: 'awaiting_workspace' })

/** No workspace yet: the team binds one, or founding creates it (README section 16). Only decided here; `founding.ts` carries it out. */
async function evaluateUnbound(client: Queryable, row: SubscriptionRow, ctx: FoundingContext): Promise<Hold> {
  if (!mayBeFounded(row) || !await foundingEnabled(client)) {
    await reportAwaitingWorkspace(client, row)
    return 'unbound'
  }
  // Another process than the worker does not know the team's account: it leaves a held row to the worker's next pass.
  if (!ctx.supportAccount && row.hold === 'founding_held') return 'founding_held'
  const decision = ctx.supportAccount ? await decideFounding(client, row, ctx.supportAccount) : undefined
  if (decision && 'held' in decision) {
    await openIssue(client, { kind: 'founding_held', subject: subjectOf(row), detail: { code: decision.held } })
    await reportDelivery(client, { subscriptionId: row.subscription_id, state: 'pending', reason: decision.held })
    return 'founding_held'
  }
  await reportAwaitingWorkspace(client, row)
  return 'founding'
}

/** The workspace is being built, whatever the subscription says meanwhile: its lifecycle applies once it is active. A quarantined build waits for the operator. */
async function evaluateBuild(client: Queryable, row: SubscriptionRow, stage: OnboardingStage): Promise<Hold> {
  if (stage !== 'needs_intervention') {
    await reportAwaitingWorkspace(client, row)
    return 'founding'
  }
  if (row.snapshot.status === 'ended') {
    // Nobody waits for it any more, so its issue goes. The hold stays: the pass must end the workspace if the operator recovers the build.
    await resolveIssue(client, 'founding_failed', subjectOf(row))
    return 'founding_failed'
  }
  await openIssue(client, { kind: 'founding_failed', subject: subjectOf(row) })
  await reportDelivery(client, { subscriptionId: row.subscription_id, state: 'failed', reason: 'founding_failed' })
  return 'founding_failed'
}

/** The deletion of this workspace has stopped its access: `final` past its point of no return, `open` while it can still be withdrawn. */
async function retirementOf(client: Queryable, tenantId: string): Promise<'final' | 'open' | undefined> {
  const request = (await client.query(`SELECT d.committed_at IS NOT NULL AS committed FROM tenant_deletion_requests d JOIN customers c ON c.id=d.customer_id
    WHERE c.tenant_id=$1 AND d.state IN ('deleting','deleted')`, [tenantId])).rows[0]
  return request && (request.committed ? 'final' : 'open')
}

async function evaluateLocked(client: PoolClient, row: SubscriptionRow, ctx: FoundingContext): Promise<Hold | null> {
  const tenantId = row.control_tenant_id
  if (!tenantId) return evaluateUnbound(client, row, ctx)
  const state = await lockTenant(client, tenantId)
  if (!state) return 'tenant_unavailable'
  if (state.source !== SOURCE) {
    // No delivery of this source is left: the source changes only while no job stands (`switchSource`).
    await resolveDeliveryFailed(client, row)
    return 'other_source'
  }
  // Nothing is written for a workspace being deleted. While the deletion can be withdrawn the hold keeps the row in the pass, which then goes on.
  const retirement = await retirementOf(client, tenantId)
  if (retirement === 'open') return 'tenant_unavailable'
  if (retirement === 'final') {
    await resolveDeliveryFailed(client, row)
    return null
  }
  const stage = await foundedStageOf(client, tenantId)
  if (stage && !(await foundingDrift(client, tenantId, row.snapshot)).length) await resolveIssue(client, 'founding_changed', subjectOf(row))
  if (stage && stage !== 'active') return evaluateBuild(client, row, stage)
  const lifecycle = await applyLifecycle(client, row, tenantId, state, ctx)
  if (lifecycle.kind === 'waiting') return lifecycle.hold
  if (lifecycle.kind === 'inactive') {
    await retireUnapplied(client, tenantId)
    if (!await standingDelivery(client, tenantId)) await resolveDeliveryFailed(client, row)
    return lifecycle.hold
  }
  return evaluateEntitlement(client, row, tenantId, state, ctx)
}

/**
 * Turns the stored snapshot of one subscription into seam writes, in the caller's transaction. Events, the pull, a pack
 * credit, a handover, a manual activation and the periodic pass all end here; a second run changes nothing. A tenant another
 * source feeds is only marked. The hold records why the subscription is not in step with its source, if it is not.
 */
export async function evaluateSubscription(client: PoolClient, subscriptionId: string, ctx: FoundingContext): Promise<void> {
  const row = await lockSubscription(client, subscriptionId)
  await recordHold(client, row, await evaluateLocked(client, row, ctx))
}
