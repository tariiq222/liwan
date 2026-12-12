import type { TelephonyQueueSnapshot } from '@liwan/contracts'

const FRESH_MS = 30_000

/** Times and counts belong to the measurement; a stalled refetch must not keep them looking live. */
export function queueSnapshotState(row: TelephonyQueueSnapshot, failed: boolean, now: number): TelephonyQueueSnapshot['state'] {
  if (failed) return 'unavailable'
  if (row.state !== 'ready') return row.state
  const measured = row.measuredAt ? Date.parse(row.measuredAt) : Number.NaN
  return Number.isFinite(measured) && now >= measured && now - measured <= FRESH_MS ? 'ready' : 'stale'
}

export function queueSnapshotCounts(row: TelephonyQueueSnapshot, failed: boolean, now: number) {
  if (queueSnapshotState(row, failed, now) !== 'ready' || row.waitingSeconds === null || row.activeCalls === null) return null
  return { waiting: row.waitingSeconds.length, active: row.activeCalls.length, longest: Math.max(0, ...row.waitingSeconds) }
}
