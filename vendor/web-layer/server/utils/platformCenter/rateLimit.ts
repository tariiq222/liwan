const WINDOW_MS = 60_000
const MAX_WRITES = 10
const MAX_KEYS = 2000
const hits = new Map<string, number[]>()

/** A sliding window per acting user for the centre's writes; false when the user has made `MAX_WRITES` in the last minute. */
export function allowPlatformWrite(actorUserId: number, now = Date.now()): boolean {
  const key = String(actorUserId)
  const recent = (hits.get(key) ?? []).filter(at => now - at < WINDOW_MS)
  if (recent.length >= MAX_WRITES) { hits.set(key, recent); return false }
  recent.push(now)
  hits.set(key, recent)
  if (hits.size > MAX_KEYS) for (const [other, times] of hits) if (!times.some(at => now - at < WINDOW_MS)) hits.delete(other)
  return true
}

export function resetPlatformWriteLimitForTests(): void {
  hits.clear()
}
