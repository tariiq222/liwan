import type { SubscriptionSnapshot } from '../events/catalogue.js'

/** What the source asks of the tenant's seam status. */
export type WantedLifecycle = 'active' | 'suspended' | 'ended'

const DAY_MS = 86_400_000

/**
 * `ended` when the source says so; `active` when it says `founding` or `active`, or `suspended` while a manual activation is
 * live; otherwise `suspended`.
 */
export function wantedLifecycle(snapshot: Pick<SubscriptionSnapshot, 'status'>, liveManualActivation: boolean): WantedLifecycle {
  if (snapshot.status === 'ended') return 'ended'
  if (snapshot.status === 'suspended') return liveManualActivation ? 'active' : 'suspended'
  return 'active'
}

type Confirmable = { revision: number; pull_seen_revision: number | null }

/**
 * The gate for a restrictive change (suspend, end): a reconciliation pull saw this subscription at the stored revision or a
 * later one, so the source itself confirms what an event said. A pass that did not return the row confirms nothing.
 */
export function restrictiveConfirmed(row: Confirmable): boolean {
  return row.pull_seen_revision !== null && row.pull_seen_revision >= row.revision
}

/**
 * A manual activation lapses when its `valid_until` day is over and the gate holds for the end of that day too: the row is
 * confirmed, and a pull that started after that day (and after the snapshot was stored) finished successfully.
 */
export function activationLapsed(validUntil: string, row: Confirmable & { stored_at: Date }, watermark: Date | null, now: Date): boolean {
  const over = new Date(Date.parse(`${validUntil}T00:00:00Z`) + DAY_MS)
  if (now.getTime() < over.getTime() || !restrictiveConfirmed(row)) return false
  return watermark !== null && watermark.getTime() > Math.max(row.stored_at.getTime(), over.getTime())
}
