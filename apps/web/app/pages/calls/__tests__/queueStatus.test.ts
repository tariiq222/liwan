import { describe, expect, it } from 'vitest'
import { queueSnapshotState, queueSnapshotCounts } from '../../../composables/telephony/queueStatus'

const row = { queue: { id: 1, name: 'Support' }, state: 'ready' as const, measuredAt: '2026-12-12T08:00:00Z', waitingSeconds: [20, 4], activeCalls: [{ agent: { id: 2, name: 'Agent' }, connectedSeconds: 60 }] }
const now = Date.parse('2026-12-12T08:00:10Z')

describe('queue snapshot freshness', () => {
  it('shows measured counts only while fresh and suppresses them on refetch failure', () => {
    expect(queueSnapshotCounts(row, false, now)).toEqual({ waiting: 2, active: 1, longest: 20 })
    expect(queueSnapshotCounts(row, true, now)).toBeNull()
    expect(queueSnapshotState(row, true, now)).toBe('unavailable')
  })
  it('ages cached data during a stalled request without growing caller durations', () => {
    expect(queueSnapshotState(row, false, now + 30_000)).toBe('stale')
    expect(queueSnapshotCounts(row, false, now + 30_000)).toBeNull()
    expect(queueSnapshotCounts({ ...row, measuredAt: null }, false, now)).toBeNull()
    expect(queueSnapshotCounts({ ...row, waitingSeconds: [], activeCalls: [] }, false, now)).toEqual({ waiting: 0, active: 0, longest: 0 })
  })
  it('keeps warming, unknown and future measurements explicit', () => {
    expect(queueSnapshotState({ ...row, state: 'warming', measuredAt: null, waitingSeconds: null, activeCalls: null }, false, now)).toBe('warming')
    expect(queueSnapshotState({ ...row, measuredAt: '2026-12-12T09:00:00Z' }, false, now)).toBe('stale')
  })
})
