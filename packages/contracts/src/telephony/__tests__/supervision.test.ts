import { describe, expect, it } from 'vitest'
import { TelephonySupervisionSchema } from '../supervision'

const queue = { queue: { id: 1, name: 'Support' }, state: 'ready', measuredAt: '2026-12-12T08:00:00Z', waitingSeconds: [20, 5], activeCalls: [{ agent: { id: 2, name: 'Agent' }, connectedSeconds: 30 }] }
const snapshot = { items: [queue], total: 1, cellState: 'ready' }

describe('supervisor queue snapshots', () => {
  it('accepts fresh, stale, empty and explicitly unknown snapshots', () => {
    expect(TelephonySupervisionSchema.parse(snapshot)).toEqual(snapshot)
    expect(TelephonySupervisionSchema.safeParse({ ...snapshot, items: [{ ...queue, state: 'stale' }] }).success).toBe(true)
    expect(TelephonySupervisionSchema.safeParse({ items: [], total: 0, cellState: 'unknown' }).success).toBe(true)
    expect(TelephonySupervisionSchema.safeParse({ ...snapshot, cellState: 'unavailable', items: [{ ...queue, state: 'unavailable', waitingSeconds: null, activeCalls: null }] }).success).toBe(true)
  })
  it('rejects callers, recordings, negative durations and counters invented during an outage', () => {
    for (const row of [{ ...queue, caller: '+966500000000' }, { ...queue, recordingUrl: '/private' }, { ...queue, waitingSeconds: [-1] }, { ...queue, state: 'warming' }, { ...queue, measuredAt: null }]) {
      expect(TelephonySupervisionSchema.safeParse({ ...snapshot, items: [row] }).success).toBe(false)
    }
  })
})
