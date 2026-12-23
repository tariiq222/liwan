import { randomUUID } from 'node:crypto'
import type { Queryable } from './mapping.js'

// The rows of billing_source_activations: the record of why a subscription was or is active. Automatic rows are history;
// at most one manual row per subscription is live. Kept apart from activation.ts, whose operator calls evaluate a subscription,
// so evaluate.ts can read these rows without an import cycle.

export type EndCause = 'superseded' | 'revoked' | 'lapsed'
export type LiveActivation = { id: string; validUntil: string }

const SYSTEM_ACTOR = 'billing_source'

/** The live manual activation of the subscription, with its last day as `YYYY-MM-DD`. */
export async function liveManualActivation(client: Queryable, subscriptionId: string): Promise<LiveActivation | undefined> {
  const row = (await client.query("SELECT id,valid_until::text AS valid_until FROM billing_source_activations WHERE subscription_id=$1 AND kind='manual' AND ended_at IS NULL", [subscriptionId])).rows[0]
  return row ? { id: row.id, validUntil: row.valid_until } : undefined
}

export async function endActivation(client: Queryable, id: string, cause: EndCause, endedBy: string): Promise<boolean> {
  const ended = await client.query('UPDATE billing_source_activations SET ended_at=now(),end_cause=$2,ended_by=$3 WHERE id=$1 AND ended_at IS NULL', [id, cause, endedBy])
  return ended.rowCount === 1
}

/** A later snapshot that says `founding` or `active` ends the live manual activation. */
export async function supersedeManualActivation(client: Queryable, subscriptionId: string): Promise<void> {
  await client.query("UPDATE billing_source_activations SET ended_at=now(),end_cause='superseded',ended_by=$2 WHERE subscription_id=$1 AND kind='manual' AND ended_at IS NULL", [subscriptionId, SYSTEM_ACTOR])
}

/** The source said `founding` or `active` and the tenant was not active before: the history row of that revision. */
export async function recordAutomaticActivation(client: Queryable, subscriptionId: string, revision: number): Promise<void> {
  await client.query("INSERT INTO billing_source_activations(id,subscription_id,kind,actor,reason,revision) VALUES($1,$2,'automatic',$3,'source_status_active',$4)",
    [randomUUID(), subscriptionId, SYSTEM_ACTOR, revision])
}

export async function insertManualActivation(client: Queryable, input: { subscriptionId: string; actor: string; reason: string; validUntil: string }): Promise<string> {
  const id = randomUUID()
  await client.query("INSERT INTO billing_source_activations(id,subscription_id,kind,actor,reason,valid_until) VALUES($1,$2,'manual',$3,$4,$5::date)",
    [id, input.subscriptionId, input.actor, input.reason, input.validUntil])
  return id
}
