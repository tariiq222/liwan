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

/**
 * The gate for a restrictive change (suspend, end): a reconciliation pull that started after the snapshot was stored finished
 * successfully, so it would have returned any newer revision. Both times are the database clock's.
 */
export function restrictiveConfirmed(row: { stored_at: Date }, watermark: Date | null): boolean {
  return watermark !== null && watermark.getTime() > row.stored_at.getTime()
}

/**
 * A manual activation lapses when its `valid_until` day is over and the gate holds for the end of that day too: a pull that
 * started after it (and after the snapshot was stored) found nothing newer.
 */
export function activationLapsed(validUntil: string, row: { stored_at: Date }, watermark: Date | null, now: Date): boolean {
  const over = new Date(Date.parse(`${validUntil}T00:00:00Z`) + DAY_MS)
  if (now.getTime() < over.getTime()) return false
  return restrictiveConfirmed({ stored_at: row.stored_at.getTime() > over.getTime() ? row.stored_at : over }, watermark)
}
