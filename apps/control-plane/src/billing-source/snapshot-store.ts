import { isDeepStrictEqual } from 'node:util'
import type { PoolClient } from 'pg'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { EventRejected } from '../events/handler.js'
import { supersedeManualActivation } from './activation-records.js'
import { evaluateSubscription } from './evaluate.js'
import { firstFoundingMode, foundingDrift, maskSnapshot, type FoundingContext } from './founding-state.js'
import { openIssue } from './issues.js'

type Stored = { revision: number; status: string; snapshot: SubscriptionSnapshot; control_tenant_id: string | null; erased_at: Date | null }

/** The row of this subscription, locked; undefined when it has none yet. */
async function lockStored(client: PoolClient, subscriptionId: string): Promise<Stored | undefined> {
  return (await client.query('SELECT revision,status,snapshot,control_tenant_id,erased_at FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [subscriptionId])).rows[0]
}

/** Inserts the first snapshot, with the founding mode it keeps; false when a concurrent writer committed it first (its row is then locked and compared). */
async function insertFirst(client: PoolClient, snapshot: SubscriptionSnapshot, origin: 'event' | 'pull'): Promise<boolean> {
  const inserted = await client.query(`INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,pull_seen_revision,founding_mode)
    VALUES($1,$2,$3::jsonb,$4,$5,$6)
    ON CONFLICT (subscription_id) DO NOTHING`, [snapshot.id, snapshot.revision, JSON.stringify(snapshot), origin, origin === 'pull' ? snapshot.revision : null, await firstFoundingMode(client)])
  return inserted.rowCount === 1
}

async function replace(client: PoolClient, snapshot: SubscriptionSnapshot, origin: 'event' | 'pull'): Promise<void> {
  await client.query(`UPDATE billing_source_subscriptions SET revision=$2,snapshot=$3::jsonb,origin=$4,stored_at=clock_timestamp(),
    pull_seen_revision=CASE WHEN $4='pull' THEN $2 ELSE pull_seen_revision END WHERE subscription_id=$1`,
    [snapshot.id, snapshot.revision, JSON.stringify(snapshot), origin])
}

/** The pull saw the stored revision again: that confirms what an event stored, and the held subscription is evaluated with it. */
async function confirmSeen(client: PoolClient, snapshot: SubscriptionSnapshot, ctx: FoundingContext): Promise<void> {
  const advanced = await client.query('UPDATE billing_source_subscriptions SET pull_seen_revision=$2 WHERE subscription_id=$1 AND pull_seen_revision IS DISTINCT FROM $2', [snapshot.id, snapshot.revision])
  if (advanced.rowCount) await evaluateSubscription(client, String(snapshot.id), ctx)
}

/** The body of a snapshot without `updated_at`: Odoo's `write_date` moves at the same revision (a usage or delivery write), so it is no part of a revision's identity. */
const withoutUpdatedAt = ({ updated_at: _updatedAt, ...body }: SubscriptionSnapshot) => body

/** What a restrictive change rests on: a pull that returns the same status and coverage confirms it, whatever else moved. */
const sameStanding = (a: SubscriptionSnapshot, b: SubscriptionSnapshot) => a.status === b.status && a.covered_until === b.covered_until

/**
 * A snapshot of the same revision is a replay unless its body differs beyond `updated_at`, which means two bodies for one
 * revision: the team is told. What a workspace is founded from is what the pull says, whoever sent the other body: on an unbound
 * row the pulled one replaces the stored one. On a bound row the stored one stays, and a pull that returns its status and coverage
 * still confirms the stored revision, so a field the source adds later raises an issue but cannot freeze a suspension. A lower
 * revision from the pull means the source went backwards (a restore of Liwan).
 */
async function refuseOlder(client: PoolClient, stored: Stored, snapshot: SubscriptionSnapshot, origin: 'event' | 'pull', ctx: FoundingContext): Promise<'stored' | 'unchanged' | 'older'> {
  const subject = `subscription:${snapshot.id}`
  if (snapshot.revision === stored.revision) {
    const sameBody = isDeepStrictEqual(withoutUpdatedAt(stored.snapshot), withoutUpdatedAt(snapshot))
    if (!sameBody) await openIssue(client, { kind: 'revision_conflict', subject, detail: { revision: snapshot.revision } })
    if (origin === 'pull' && !sameBody && !stored.control_tenant_id) {
      await replace(client, snapshot, origin)
      await evaluateSubscription(client, String(snapshot.id), ctx)
      return 'stored'
    }
    if (origin === 'pull' && (sameBody || sameStanding(stored.snapshot, snapshot))) await confirmSeen(client, snapshot, ctx)
    return 'unchanged'
  }
  if (origin === 'pull') await openIssue(client, { kind: 'revision_regressed', subject, detail: { stored: stored.revision, pulled: snapshot.revision } })
  return 'older'
}

/** `ended` is terminal: a later snapshot with another status is refused (an event is rejected, the pull opens an issue). Only the pull takes an
 * unbound row out of it: nothing here has ended yet, and the event that said so may have been forged. */
async function refusesReopen(client: PoolClient, stored: Stored, snapshot: SubscriptionSnapshot, origin: 'event' | 'pull'): Promise<boolean> {
  if (stored.status !== 'ended' || snapshot.status === 'ended') return false
  if (origin === 'event') throw new EventRejected('subscription_ended')
  if (!stored.control_tenant_id) return false
  await openIssue(client, { kind: 'ended_reopen_refused', subject: `subscription:${snapshot.id}`, detail: { revision: snapshot.revision } })
  return true
}

/** A login or an address changed after the workspace was founded with another one: nothing follows it, so the team is told which. */
async function reportFoundingChange(client: PoolClient, stored: Stored, snapshot: SubscriptionSnapshot): Promise<void> {
  const same = snapshot.admin.login === stored.snapshot.admin.login && snapshot.workspace_slug === stored.snapshot.workspace_slug
  if (!stored.control_tenant_id || same) return
  const fields = await foundingDrift(client, stored.control_tenant_id, snapshot)
  if (fields.length) await openIssue(client, { kind: 'founding_changed', subject: `subscription:${snapshot.id}`, detail: { fields: fields.join(',') } })
}

/**
 * Stores the snapshot when its revision is higher than the stored one, in the caller's transaction, then evaluates the
 * subscription. The row lock serialises an event and a pull of the same subscription: the second sees an older or equal
 * revision. The revision decides, never the arrival order, the sequence or the event type. A row erased with its workspace
 * stays erased: what arrives for it is masked before it is compared or stored.
 */
export async function applySnapshot(client: PoolClient, received: SubscriptionSnapshot, origin: 'event' | 'pull', ctx: FoundingContext): Promise<'stored' | 'unchanged' | 'older'> {
  const subscriptionId = String(received.id)
  let stored = await lockStored(client, subscriptionId)
  if (!stored) {
    if (await insertFirst(client, received, origin)) {
      await evaluateSubscription(client, subscriptionId, ctx)
      return 'stored'
    }
    stored = await lockStored(client, subscriptionId)
  }
  if (!stored) throw new Error('billing_source_snapshot_missing')
  const snapshot = stored.erased_at ? maskSnapshot(received) : received
  if (snapshot.revision <= stored.revision) return refuseOlder(client, stored, snapshot, origin, ctx)
  if (await refusesReopen(client, stored, snapshot, origin)) return 'unchanged'
  await replace(client, snapshot, origin)
  await reportFoundingChange(client, stored, snapshot)
  if (snapshot.status !== 'suspended' && snapshot.status !== 'ended') await supersedeManualActivation(client, subscriptionId)
  await evaluateSubscription(client, subscriptionId, ctx)
  return 'stored'
}
