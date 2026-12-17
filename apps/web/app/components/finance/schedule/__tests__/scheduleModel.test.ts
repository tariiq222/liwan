import { describe, expect, it } from 'vitest'
import { FinanceActionBlockReasonSchema, FinanceHoldReasonSchema, FinanceScheduleInputSchema, type FinanceSchedule } from '@liwan/contracts'
import ar from '../../../../../i18n/locales/ar/finance.json'
import en from '../../../../../i18n/locales/en/finance.json'
import {
  buildScheduleInput,
  hasScheduleDraftErrors,
  holdNextStepKey,
  holdReasonKey,
  isPeriodicSchedule,
  isScheduled,
  scheduleDraftDirty,
  scheduleDraftFromRecord,
  scheduleErrorKey,
  scheduleStatusBadge,
  validateScheduleDraft,
} from '../scheduleModel'

const unscheduled: FinanceSchedule = {
  auto_post: 'no',
  until: null,
  origin_id: null,
  author: null,
  held: null,
}

const monthly: FinanceSchedule = {
  auto_post: 'monthly',
  until: '2027-06-30',
  origin_id: 14,
  author: { id: 7, name: 'سارة القحطاني' },
  held: null,
}

describe('scheduleModel', () => {
  it('classifies schedule states and compact list badges', () => {
    expect(isScheduled(unscheduled)).toBe(false)
    expect(isScheduled(monthly)).toBe(true)
    expect(isPeriodicSchedule('at_date')).toBe(false)
    expect(isPeriodicSchedule('monthly')).toBe(true)

    expect(scheduleStatusBadge(unscheduled)).toBeNull()
    expect(scheduleStatusBadge(monthly)).toEqual({ tone: 'info', labelKey: 'finance.recurring.frequency.monthly' })
    expect(scheduleStatusBadge({ ...monthly, held: { reason: 'period_locked' } })).toEqual({ tone: 'warning', labelKey: 'finance.recurring.status.held' })
  })

  it('builds a valid contract input and strips until for at_date schedules', () => {
    const draft = scheduleDraftFromRecord(unscheduled)
    expect(draft).toEqual({ autoPost: 'monthly', until: null })

    const periodicPayload = buildScheduleInput({ autoPost: 'quarterly', until: '2027-12-31' })
    expect(FinanceScheduleInputSchema.parse(periodicPayload)).toEqual({ auto_post: 'quarterly', until: '2027-12-31' })

    const oncePayload = buildScheduleInput({ autoPost: 'at_date', until: '2027-12-31' })
    expect(FinanceScheduleInputSchema.parse(oncePayload)).toEqual({ auto_post: 'at_date', until: null })
  })

  it('validates that periodic until is not earlier than the document date', () => {
    expect(hasScheduleDraftErrors(validateScheduleDraft({ autoPost: 'monthly', until: '2026-12-01' }, '2026-12-15'))).toBe(true)
    expect(hasScheduleDraftErrors(validateScheduleDraft({ autoPost: 'monthly', until: '2026-12-15' }, '2026-12-15'))).toBe(false)
    expect(hasScheduleDraftErrors(validateScheduleDraft({ autoPost: 'at_date', until: '2026-12-01' }, '2026-12-15'))).toBe(false)
  })

  it('tracks dirty state ignoring stale until on at_date', () => {
    const initial = scheduleDraftFromRecord(monthly)
    expect(scheduleDraftDirty({ ...initial }, initial)).toBe(false)
    expect(scheduleDraftDirty({ ...initial, until: '2027-12-31' }, initial)).toBe(true)
    expect(scheduleDraftDirty({ autoPost: 'at_date', until: '2027-01-01' }, { autoPost: 'at_date', until: null })).toBe(false)
  })

  it('maps server error codes including approval refusals', () => {
    expect(scheduleErrorKey('module_disabled')).toBe('finance.recurring.errors.moduleDisabled')
    expect(scheduleErrorKey('not_schedulable')).toBe('finance.recurring.errors.notSchedulable')
    expect(scheduleErrorKey('approval_frozen')).toBe('finance.approval.errors.approval_frozen')
    expect(scheduleErrorKey('unknown_code')).toBeNull()
  })

  it('provides Arabic and English copy for every hold reason, next step, and block reason in the contract', () => {
    for (const reason of FinanceHoldReasonSchema.options) {
      expect(holdReasonKey(reason)).toBe(`finance.recurring.holdReasons.${reason}`)
      expect(holdNextStepKey(reason)).toBe(`finance.recurring.holdNextStep.${reason}`)
      expect(ar.finance.recurring.holdReasons[reason]).toBeTruthy()
      expect(en.finance.recurring.holdReasons[reason]).toBeTruthy()
      expect(ar.finance.recurring.holdNextStep[reason]).toBeTruthy()
      expect(en.finance.recurring.holdNextStep[reason]).toBeTruthy()
    }
    for (const reason of FinanceActionBlockReasonSchema.options) {
      expect(ar.finance.actionBlocked[reason]).toBeTruthy()
      expect(en.finance.actionBlocked[reason]).toBeTruthy()
    }
  })
})
