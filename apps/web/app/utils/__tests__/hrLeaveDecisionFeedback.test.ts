import { describe, expect, it } from 'vitest'
import { hrLeaveDecisionFeedback } from '../hrLeaveDecisionFeedback'

describe('hrLeaveDecisionFeedback', () => {
  it.each([
    ['validate', 'hr.leave.decided.final'],
    ['validate1', 'hr.leave.decided.waitsForHr'],
    ['refuse', 'hr.leave.decided.refused'],
    ['done', 'hr.leave.decided.final'],
    ['pending', 'hr.leave.decided.waitsForNextStage'],
    ['rejected', 'hr.leave.decided.refused'],
  ] as const)('maps %s to %s', (state, key) => {
    expect(hrLeaveDecisionFeedback(state)).toBe(key)
  })

  it.each(['confirm', 'cancel', 'draft', 'returned', 'withdrawn'] as const)(
    'returns null for non-decision state %s',
    (state) => {
      expect(hrLeaveDecisionFeedback(state)).toBeNull()
    },
  )

  it('throws on an unknown state instead of falling back', () => {
    expect(() => hrLeaveDecisionFeedback('unknown' as never)).toThrow('Unexpected leave decision state: unknown')
  })
})
