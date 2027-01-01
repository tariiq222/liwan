import { describe, expect, it } from 'vitest'
import { reportCompanyContext, reportCsv, reportFilters } from '../../../components/telephony/queueReport'
import { canReachPath } from '../../../utils/accessPolicy'

const metrics = { total: 2, answered: 1, abandoned: 1, other: 0, waitSeconds: 10, waitCount: 2, averageWaitSeconds: 5, talkSeconds: 40, talkCount: 1, averageTalkSeconds: 40, handleSeconds: 50, averageHandleSeconds: 50, recordingsAvailable: null }

describe('queue report filters and export', () => {
  it('defaults to this month and preserves dates and positive filters from direct links', () => {
    expect(reportFilters({}, '2026-11-25')).toEqual({ from: '2026-11-01', to: '2026-11-25', queueId: undefined, user_id: undefined })
    expect(reportFilters({ from: '2026-10-10', to: '2026-10-20', queueId: '3', user_id: '4' }, '2026-11-25')).toEqual({ from: '2026-10-10', to: '2026-10-20', queueId: 3, user_id: 4 })
  })
  it('preserves an explicit scheduled-report timezone and leaves validation to the API', () => {
    expect(reportFilters({ from: '2026-12-01', to: '2026-12-11', timeZone: 'Asia/Riyadh', queueId: '8' }, '2026-12-12')).toEqual({ from: '2026-12-01', to: '2026-12-11', timeZone: 'Asia/Riyadh', queueId: 8, user_id: undefined })
    expect(reportFilters({ timeZone: ['America/New_York', 'UTC'] }, '2026-12-12').timeZone).toBe('America/New_York')
    expect(reportFilters({ timeZone: 'Wrong/Zone' }, '2026-12-12').timeZone).toBe('Wrong/Zone')
    expect(reportFilters({}, '2026-12-12')).not.toHaveProperty('timeZone')
  })
  it('exports aggregate values with BOM and escapes formulas, quotes, commas, and newlines', () => {
    const result = reportCsv({ from: '2026-11-25', to: '2026-11-25', timeZone: 'Asia/Riyadh', summary: metrics, byQueue: [{ queue: { id: 1, name: ' =SUM(1,2)\n"x"' }, ...metrics }], byAgent: [], byDate: [] }, key => key)
    expect(result.startsWith('\uFEFF')).toBe(true)
    expect(result).toContain('"\' =SUM(1,2)\n""x"""')
    expect(result).toContain('"2","1","1","0","10","2","5","40","1","40",""')
    expect(result).not.toContain('url')
  })
})

describe('queue report page authorization', () => {
  const identity = (capabilities: string[], features = ['telephony.enabled', 'telephony.queues']) => ({ capabilities, platform: { readable_features: features, writable_features: features } })
  it('requires supervision and queues without granting listening', () => {
    expect(canReachPath(identity(['telephony.use']), '/calls/reports')).toBe(false)
    expect(canReachPath(identity(['telephony.use', 'telephony.supervise']), '/calls/reports')).toBe(true)
    expect(canReachPath(identity(['telephony.use', 'telephony.supervise'], ['telephony.enabled']), '/calls/reports')).toBe(false)
  })
})


describe('protected report company context', () => {
  it('preserves explicit company values exactly and leaves ordinary links unchanged', () => {
    expect(reportFilters({ companyId: '12' }, '2026-12-12').companyId).toBe('12')
    expect(reportFilters({ companyId: ['12', '12'] }, '2026-12-12').companyId).toEqual(['12', '12'])
    expect(reportFilters({}, '2026-12-12')).not.toHaveProperty('companyId')
  })
  it('matches only one positive decimal company id against the active company', () => {
    expect(reportCompanyContext(undefined, 1)).toBe('none')
    expect(reportCompanyContext('1', 1)).toBe('match')
    expect(reportCompanyContext('2', 1)).toBe('mismatch')
    expect(reportCompanyContext('1', undefined)).toBe('mismatch')
    for (const value of ['', null, '0', '-1', '1.0', '1e0', ' 1', '01', 'x', ['1'], ['1', '1'], '9007199254740992']) {
      expect(reportCompanyContext(value, 1)).toBe('invalid')
    }
  })
})
