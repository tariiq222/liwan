/**
 * The edge gives every signed-in browser behind one address a shared allowance; this budget keeps one session from
 * taking all of it. A token bucket per verified session: a burst of the full capacity, then the refill rate.
 * Sessions are keyed by the caller's digest: never a raw cookie or an identity.
 * Entries stay in the order of their last charge, so the idle and the least recently charged are always the first.
 * Eviction fails open: a dropped session starts from a full bucket.
 * Times come from the process's monotonic clock, because a wall clock set back would lock an empty bucket until it caught up.
 */
export function createSessionBudget({ capacity, refillPerSecond, maxSessions }: { capacity: number, refillPerSecond: number, maxSessions: number }) {
  // After this long without a charge a bucket is full again, so its entry says nothing a missing one does not.
  const idleMs = capacity / refillPerSecond * 1_000
  type Bucket = { tokens: number, at: number }
  const buckets = new Map<string, Bucket>()

  function dropIdle(now: number): void {
    for (const [key, { at }] of buckets) {
      if (now - at < idleMs) return
      buckets.delete(key)
    }
  }

  function tokensAt(bucket: Bucket, now: number): number {
    // A clock that goes back counts as no time passed, and the refill continues from there.
    if (now < bucket.at) bucket.at = now
    return Math.min(capacity, bucket.tokens + (now - bucket.at) / 1_000 * refillPerSecond)
  }

  /** Whether the session has no token now. It takes nothing, and neither creates an entry nor moves one in the order. */
  function isEmpty(key: string, now = performance.now()): boolean {
    const bucket = buckets.get(key)
    return bucket !== undefined && tokensAt(bucket, now) < 1
  }

  /** Takes one token and reports whether there was one. A refusal takes nothing. */
  function charge(key: string, now = performance.now()): boolean {
    dropIdle(now)
    const tokens = tokensAt(buckets.get(key) ?? { tokens: capacity, at: now }, now)
    if (tokens < 1) return false
    buckets.delete(key)
    if (buckets.size >= maxSessions) buckets.delete(buckets.keys().next().value!)
    buckets.set(key, { tokens: tokens - 1, at: now })
    return true
  }

  return { charge, isEmpty, stats: () => ({ sessions: buckets.size }) }
}
