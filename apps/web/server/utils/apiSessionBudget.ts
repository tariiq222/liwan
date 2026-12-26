/**
 * The edge gives every signed-in browser behind one address a shared allowance; this budget keeps one session from
 * taking all of it. A token bucket per verified session: a burst of the full capacity, then the refill rate.
 * Sessions are keyed by the caller's digest: never a raw cookie or an identity.
 * Entries stay in the order of their last charge, so the idle and the least recently charged are always the first.
 * Eviction fails open: a dropped session starts from a full bucket.
 */
export function createSessionBudget({ capacity, refillPerSecond, maxSessions }: { capacity: number, refillPerSecond: number, maxSessions: number }) {
  // After this long without a charge a bucket is full again, so its entry says nothing a missing one does not.
  const idleMs = capacity / refillPerSecond * 1_000
  const buckets = new Map<string, { tokens: number, at: number }>()

  function dropIdle(now: number): void {
    for (const [key, { at }] of buckets) {
      if (now - at < idleMs) return
      buckets.delete(key)
    }
  }

  /** Takes one token and reports whether there was one. A refusal takes nothing and leaves the entry as it was. */
  function charge(key: string, now = Date.now()): boolean {
    dropIdle(now)
    const bucket = buckets.get(key) ?? { tokens: capacity, at: now }
    // A clock set back refills nothing instead of draining the bucket.
    const refill = Math.max(0, now - bucket.at) / 1_000 * refillPerSecond
    const tokens = Math.min(capacity, bucket.tokens + refill)
    if (tokens < 1) return false
    buckets.delete(key)
    if (buckets.size >= maxSessions) buckets.delete(buckets.keys().next().value!)
    buckets.set(key, { tokens: tokens - 1, at: now })
    return true
  }

  return { charge, stats: () => ({ sessions: buckets.size }) }
}
