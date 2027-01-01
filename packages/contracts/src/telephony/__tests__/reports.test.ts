import { describe, expect, it } from 'vitest'
import { TelephonyQueueReportSchema } from '../index'

const metrics = { total: 2, answered: 1, abandoned: 1, other: 0, waitSeconds: 30, waitCount: 2, averageWaitSeconds: 15, talkSeconds: 45, talkCount: 1, averageTalkSeconds: 45, handleSeconds: 55, averageHandleSeconds: 55, recordingsAvailable: null }
const report = { from: '2026-11-25', to: '2026-11-25', timeZone: 'Asia/Riyadh', summary: metrics, byQueue: [{ queue: { id: 1, name: 'الدعم' }, ...metrics }], byAgent: [{ agent: null, offered: 1, missed: 0, ...metrics }], byDate: [{ date: '2026-11-25', ...metrics }] }

const agentRow = (change: Record<string, number>) => TelephonyQueueReportSchema.safeParse({
  ...report,
  byAgent: [{ agent: null, ...metrics, total: 4, other: 2, ...change }],
})

describe('queue report wire contract', () => {
  it('an agent row counts offers as answered plus missed', () => {
    expect(agentRow({ answered: 1, missed: 2, offered: 3 }).success).toBe(true)
    expect(agentRow({ answered: 1, missed: 2, offered: 2 }).success).toBe(false)
  })
  it('handling time is never below talk time', () => {
    expect(TelephonyQueueReportSchema.safeParse({ ...report, summary: { ...metrics, talkSeconds: 90, handleSeconds: 80 } }).success).toBe(false)
  })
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
