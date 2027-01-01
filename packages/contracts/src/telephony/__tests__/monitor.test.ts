import { describe, expect, it } from 'vitest'
import { TelephonyMonitorNoticeSchema, TelephonyMonitorRequestSchema } from '../index'

const request = { requested: true, extension: { id: 2, number: '1001', userName: 'Agent' } }

describe('call monitoring wire contract', () => {
  it('accepts a requested monitor with the extension that listens', () => {
    expect(TelephonyMonitorRequestSchema.parse(request)).toEqual(request)
  })
  it('refuses an unrequested monitor, a missing extension and an extra key', () => {
    for (const change of [{ requested: false }, { extension: null }, { extra: 1 }]) {
      expect(TelephonyMonitorRequestSchema.safeParse({ ...request, ...change }).success).toBe(false)
    }
  })
  it('tells the agent only whether the call is monitored', () => {
    expect(TelephonyMonitorNoticeSchema.parse({ monitored: false })).toEqual({ monitored: false })
    for (const bad of [{}, { monitored: 'yes' }, { monitored: true, by: 'Supervisor' }]) {
      expect(TelephonyMonitorNoticeSchema.safeParse(bad).success).toBe(false)
    }
  })
})
