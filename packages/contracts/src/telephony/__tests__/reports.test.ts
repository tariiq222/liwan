import { describe, expect, it } from 'vitest'
import { TelephonyQueueReportSchema } from '../index'

const metrics = { total: 2, answered: 1, abandoned: 1, other: 0, waitSeconds: 30, waitCount: 2, averageWaitSeconds: 15, talkSeconds: 45, talkCount: 1, averageTalkSeconds: 45, recordingsAvailable: null }
const report = { from: '2026-11-25', to: '2026-11-25', timeZone: 'Asia/Riyadh', summary: metrics, byQueue: [{ queue: { id: 1, name: 'الدعم' }, ...metrics }], byAgent: [{ agent: null, ...metrics }], byDate: [{ date: '2026-11-25', ...metrics }] }

describe('queue report wire contract', () => {
  it('accepts aggregate counts and explicit denominators with denied recording counts', () => {
    expect(TelephonyQueueReportSchema.parse(report)).toEqual(report)
  })
  it('refuses raw call details, invalid days, negative totals, and inconsistent outcomes', () => {
    expect(TelephonyQueueReportSchema.safeParse({ ...report, url: 'https://secret' }).success).toBe(false)
    expect(TelephonyQueueReportSchema.safeParse({ ...report, from: '2026-02-30' }).success).toBe(false)
    expect(TelephonyQueueReportSchema.safeParse({ ...report, summary: { ...metrics, total: -1 } }).success).toBe(false)
    expect(TelephonyQueueReportSchema.safeParse({ ...report, summary: { ...metrics, answered: 3 } }).success).toBe(false)
  })
})
