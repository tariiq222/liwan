import {
  FinanceAutoPostSchema,
  FinanceScheduleFilterSchema,
  type FinanceAutoPost,
  type FinanceHoldReason,
  type FinanceSchedule,
  type FinanceScheduleFilter,
  type FinanceScheduleInput,
} from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { financeApprovalErrorKey } from '../approvalErrors'

export type FinanceScheduleFrequency = Exclude<FinanceAutoPost, 'no'>

export const FINANCE_SCHEDULE_FREQUENCIES = FinanceAutoPostSchema.exclude(['no']).options
export const FINANCE_SCHEDULE_FILTERS = FinanceScheduleFilterSchema.options satisfies readonly FinanceScheduleFilter[]

export interface FinanceScheduleDraft {
  autoPost: FinanceScheduleFrequency
  until: string | null
}

export interface FinanceScheduleDraftErrors {
  untilBeforeDate: boolean
}

export function isPeriodicSchedule(autoPost: FinanceAutoPost): boolean {
  return autoPost === 'monthly' || autoPost === 'quarterly' || autoPost === 'yearly'
}

export function isScheduled(schedule: FinanceSchedule): boolean {
  return schedule.auto_post !== 'no'
}

export function isHeldSchedule(schedule: FinanceSchedule): boolean {
  return schedule.held !== null
}

/** Compact badge for lists and record headers: held takes precedence over active frequency. */
export function scheduleStatusBadge(schedule: FinanceSchedule): { tone: StatusTone; labelKey: string } | null {
  if (schedule.held) return { tone: 'warning', labelKey: 'finance.recurring.status.held' }
  if (schedule.auto_post !== 'no') return { tone: 'info', labelKey: `finance.recurring.frequency.${schedule.auto_post}` }
  return null
}

export function scheduleDraftFromRecord(schedule: FinanceSchedule): FinanceScheduleDraft {
  return {
    autoPost: schedule.auto_post === 'no' ? 'monthly' : schedule.auto_post,
    until: isPeriodicSchedule(schedule.auto_post) ? schedule.until : null,
  }
}

export function scheduleDraftDirty(draft: FinanceScheduleDraft, initial: FinanceScheduleDraft): boolean {
  const normalizedUntil = (value: FinanceScheduleDraft) => isPeriodicSchedule(value.autoPost) ? (value.until ?? null) : null
  return draft.autoPost !== initial.autoPost || normalizedUntil(draft) !== normalizedUntil(initial)
}

export function validateScheduleDraft(draft: FinanceScheduleDraft, documentDate: string | null): FinanceScheduleDraftErrors {
  const untilBeforeDate = Boolean(
    isPeriodicSchedule(draft.autoPost)
    && draft.until
    && documentDate
    && draft.until < documentDate,
  )
  return { untilBeforeDate }
}

export function hasScheduleDraftErrors(errors: FinanceScheduleDraftErrors): boolean {
  return errors.untilBeforeDate
}

export function buildScheduleInput(draft: FinanceScheduleDraft): FinanceScheduleInput {
  return {
    auto_post: draft.autoPost,
    until: isPeriodicSchedule(draft.autoPost) ? (draft.until ?? null) : null,
  }
}

export function holdReasonKey(reason: FinanceHoldReason): string {
  return `finance.recurring.holdReasons.${reason}`
}

export function holdNextStepKey(reason: FinanceHoldReason): string {
  return `finance.recurring.holdNextStep.${reason}`
}

const ERROR_KEYS: Record<string, string> = {
  not_draft: 'finance.recurring.errors.notDraft',
  not_schedulable: 'finance.recurring.errors.notSchedulable',
  schedule_stop_required: 'finance.recurring.errors.scheduleStopRequired',
  module_disabled: 'finance.recurring.errors.moduleDisabled',
  feature_not_included: 'finance.actionBlocked.feature_not_included',
  tenant_read_only: 'finance.actionBlocked.tenant_read_only',
  tenant_suspended: 'finance.actionBlocked.tenant_suspended',
  period_locked: 'finance.recurring.errors.periodLocked',
  conflict: 'finance.recurring.errors.conflict',
  invalid: 'finance.recurring.errors.invalid',
}

export function scheduleErrorKey(code: string): string | null {
  return ERROR_KEYS[code] ?? financeApprovalErrorKey(code)
}
