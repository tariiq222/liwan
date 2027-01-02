import { HrLeaveBellKindSchema, HrLeaveBellRowSchema, HrOnboardingStepBellRowSchema, HrShiftRequestBellRowSchema, HrShiftRequestDecidedBellRowSchema } from '../index'

const row = { id: 4, kind: 'hr.leave_approved', leave_id: 9, title: '2026-11-02 - 2026-11-03', created_at: '2026-10-29T09:00:00Z', is_read: false }

describe('HrLeaveBellRowSchema', () => {
  it('accepts the decision and approver kinds', () => {
    expect(HrLeaveBellKindSchema.options).toEqual(['hr.leave_approved', 'hr.leave_refused', 'hr.leave_awaits_first_approval', 'hr.leave_awaits_final_approval'])
    for (const kind of HrLeaveBellKindSchema.options) expect(HrLeaveBellRowSchema.parse({ ...row, kind }).leave_id).toBe(9)
  })

  it('rejects a row without its leave or with another kind', () => {
    expect(() => HrLeaveBellRowSchema.parse({ ...row, leave_id: undefined })).toThrow()
    expect(() => HrLeaveBellRowSchema.parse({ ...row, kind: 'hr.leave_other' })).toThrow()
  })
})

describe('HrOnboardingStepBellRowSchema', () => {
  const step = { id: 5, kind: 'hr.onboarding_step', run_id: 3, title: 'Sign the contract', created_at: '2026-10-31T09:00:00Z', is_read: false }

  it('accepts a step row that points at its run', () => {
    expect(HrOnboardingStepBellRowSchema.parse(step).run_id).toBe(3)
  })

  it('rejects a row without its run or with another kind', () => {
    expect(() => HrOnboardingStepBellRowSchema.parse({ ...step, run_id: undefined })).toThrow()
    expect(() => HrOnboardingStepBellRowSchema.parse({ ...step, kind: 'hr.leave_approved' })).toThrow()
  })
})

describe('HrShiftRequestBellRowSchema', () => {
  const request = { id: 6, kind: 'hr.shift_change_requested', request_id: 12, title: 'Noura', created_at: '2026-10-29T09:00:00Z', is_read: false }

  it('accepts a row that points at its request', () => {
    expect(HrShiftRequestBellRowSchema.parse(request).request_id).toBe(12)
  })

  it('rejects a row without its request or with another kind', () => {
    expect(() => HrShiftRequestBellRowSchema.parse({ ...request, request_id: undefined })).toThrow()
    expect(() => HrShiftRequestBellRowSchema.parse({ ...request, kind: 'hr.warning_issued' })).toThrow()
  })
})

describe('HrShiftRequestDecidedBellRowSchema', () => {
  const applied = { id: 7, kind: 'hr.shift_request_decided', request_id: 12, title: 'Noura', outcome: 'applied', reason: null, created_at: '2026-10-30T09:00:00Z', is_read: false }

  it('accepts the two outcomes, a rejection with its reason', () => {
    expect(HrShiftRequestDecidedBellRowSchema.parse(applied).reason).toBeNull()
    expect(HrShiftRequestDecidedBellRowSchema.parse({ ...applied, outcome: 'rejected', reason: 'لا يوجد بديل' }).outcome).toBe('rejected')
  })

  it('rejects another outcome or kind and a row without its request or its reason key', () => {
    expect(() => HrShiftRequestDecidedBellRowSchema.parse({ ...applied, outcome: 'withdrawn' })).toThrow()
    expect(() => HrShiftRequestDecidedBellRowSchema.parse({ ...applied, kind: 'hr.shift_change_requested' })).toThrow()
    expect(() => HrShiftRequestDecidedBellRowSchema.parse({ ...applied, request_id: undefined })).toThrow()
    expect(() => HrShiftRequestDecidedBellRowSchema.parse({ ...applied, reason: undefined })).toThrow()
  })
})
