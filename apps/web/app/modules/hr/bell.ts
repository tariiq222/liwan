import { HrLeaveBellRowSchema, HrOnboardingStepBellRowSchema, HrInsuranceBellRowSchema, HrWarningBellRowSchema, HrShiftRequestBellRowSchema, HrShiftRequestDecidedBellRowSchema, type HrLeaveBellRow } from '@liwan/contracts'

type Translate = (key: string, named?: Record<string, unknown>) => string

const TITLE_KEYS: Record<HrLeaveBellRow['kind'], string> = {
  'hr.leave_approved': 'hr.bell.leaveApproved',
  'hr.leave_refused': 'hr.bell.leaveRefused',
  'hr.leave_awaits_first_approval': 'hr.bell.leaveAwaitsFirstApproval',
  'hr.leave_awaits_final_approval': 'hr.bell.leaveAwaitsFinalApproval',
}

/**
 * The title of an HR bell row. The server sends the leave's date range, the step's summary, the warning type's name
 * (never a warning's reason) or the name of the employee a shift change is asked for (with the outcome once decided); the sentence is worded here, in
 * the UI language. A row that does not match its contract shows its plain title instead of breaking the bell.
 */
export function hrBellTitle(row: Record<string, unknown>, t: Translate): string {
  const step = HrOnboardingStepBellRowSchema.safeParse(row)
  if (step.success) return t('hr.bell.onboardingStep', { step: step.data.title })
  const insurance = HrInsuranceBellRowSchema.safeParse(row)
  if (insurance.success) return t('hr.bell.insurancePlanExpiring', { plan: insurance.data.title })
  const warning = HrWarningBellRowSchema.safeParse(row)
  if (warning.success) return t('hr.bell.warningIssued', { type: warning.data.title })
  const shiftRequest = HrShiftRequestBellRowSchema.safeParse(row)
  if (shiftRequest.success) return t('hr.bell.shiftChangeRequested', { employee: shiftRequest.data.title })
  const outcome = HrShiftRequestDecidedBellRowSchema.safeParse(row)
  if (outcome.success) {
    const { title, outcome: result, reason } = outcome.data
    return result === 'applied'
      ? t('hr.bell.shiftRequestApplied', { employee: title })
      : t('hr.bell.shiftRequestRejected', { employee: title, reason: reason ?? '' })
  }
  const parsed = HrLeaveBellRowSchema.safeParse(row)
  if (!parsed.success) return typeof row.title === 'string' ? row.title : ''
  return t(TITLE_KEYS[parsed.data.kind], { dates: parsed.data.title })
}

/** The page a bell row opens: the HR record of a leave waiting for the reader's approval, the employee's own leave of a decision row, their onboarding tasks for a step row, their warnings, or the shift change request to decide or just decided. */
export function hrBellHref(row: Record<string, unknown>): string | null {
  if (row.kind === 'hr.warning_issued') return '/account/warnings'
  if (row.kind === 'hr.insurance_plan_expiring') return typeof row.plan_id === 'number' ? `/hr/insurance/plans/${row.plan_id}` : '/hr/insurance'
  if (row.kind === 'hr.onboarding_step') return '/account/onboarding'
  if (row.kind === 'hr.shift_change_requested' || row.kind === 'hr.shift_request_decided') return typeof row.request_id === 'number' ? `/hr/shifts/requests/${row.request_id}` : null
  if (typeof row.leave_id !== 'number') return null
  const awaitsApproval = row.kind === 'hr.leave_awaits_first_approval' || row.kind === 'hr.leave_awaits_final_approval'
  return `${awaitsApproval ? '/hr/leave' : '/account/leave'}/${row.leave_id}`
}

/** The bell's title callback: it runs while the bell renders, so the app's own translator is at hand. */
export function hrBellTitleInApp(row: Record<string, unknown>): string {
  const { $i18n } = useNuxtApp()
  return hrBellTitle(row, (key, named) => $i18n.t(key, named ?? {}))
}
