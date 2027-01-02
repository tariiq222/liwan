import { z } from 'zod'

export const HrLeaveBellKindSchema = z.enum(['hr.leave_approved', 'hr.leave_refused', 'hr.leave_awaits_first_approval', 'hr.leave_awaits_final_approval'])

/** A leave bell row as the notification list sends it; `title` is the leave's date range, after the employee's name on an approver's row, never prose. */
export const HrLeaveBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrLeaveBellKindSchema,
  leave_id: z.number().int().positive(),
  title: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export const HrOnboardingStepBellKindSchema = z.literal('hr.onboarding_step')

/** An onboarding-step bell row: it points at the plan run and its `title` is the step's summary. */
export const HrOnboardingStepBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrOnboardingStepBellKindSchema,
  run_id: z.number().int().positive(),
  title: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export const HrWarningBellKindSchema = z.literal('hr.warning_issued')

/** A warning bell row: it points at the warning and its `title` is the warning type's name, never the reason. */
export const HrWarningBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrWarningBellKindSchema,
  warning_id: z.number().int().positive(),
  title: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export const HrInsuranceBellKindSchema = z.literal('hr.insurance_plan_expiring')

/** An expiry bell row for the insurance managers: it points at the plan and its `title` is the plan name, never a member. */
export const HrInsuranceBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrInsuranceBellKindSchema,
  plan_id: z.number().int().positive(),
  title: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export const HrShiftRequestBellKindSchema = z.literal('hr.shift_change_requested')

/** A shift-change bell row for the shift managers: it points at the request and its `title` is the employee's name. */
export const HrShiftRequestBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrShiftRequestBellKindSchema,
  request_id: z.number().int().positive(),
  title: z.string(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export const HrShiftRequestDecidedBellKindSchema = z.literal('hr.shift_request_decided')

/** The outcome of a shift-change request for whoever asked: its `title` is the employee's name and `reason` says why it was rejected. */
export const HrShiftRequestDecidedBellRowSchema = z.looseObject({
  id: z.number().int().positive(),
  kind: HrShiftRequestDecidedBellKindSchema,
  request_id: z.number().int().positive(),
  title: z.string(),
  outcome: z.enum(['applied', 'rejected']),
  reason: z.string().nullable(),
  created_at: z.string(),
  is_read: z.boolean(),
})

export type HrLeaveBellKind = z.infer<typeof HrLeaveBellKindSchema>
export type HrLeaveBellRow = z.infer<typeof HrLeaveBellRowSchema>
export type HrOnboardingStepBellRow = z.infer<typeof HrOnboardingStepBellRowSchema>
export type HrWarningBellRow = z.infer<typeof HrWarningBellRowSchema>
export type HrInsuranceBellRow = z.infer<typeof HrInsuranceBellRowSchema>
export type HrShiftRequestBellRow = z.infer<typeof HrShiftRequestBellRowSchema>
export type HrShiftRequestDecidedBellRow = z.infer<typeof HrShiftRequestDecidedBellRowSchema>
