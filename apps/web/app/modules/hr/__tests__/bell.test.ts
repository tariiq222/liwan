import { describe, expect, it } from 'vitest'
import { canReachPath } from '../../../utils/accessPolicy'
import arHr from '../../../../i18n/locales/ar/hr.json'
import enHr from '../../../../i18n/locales/en/hr.json'
import manifest from '../manifest'
import { hrBellHref, hrBellTitle } from '../bell'

// A minimal vue-i18n: dotted keys into the locale file, `{name}` placeholders replaced.
const translator = (messages: object) => (key: string, named: Record<string, unknown> = {}) => {
  const message = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)
  if (typeof message !== 'string') throw new Error(`missing key ${key}`)
  return message.replace(/\{(\w+)\}/g, (_, name: string) => String(named[name]))
}

const row = (kind: string) => ({ id: 1, kind, leave_id: 7, title: '2026-11-02 - 2026-11-03', created_at: '2026-10-29T09:00:00Z', is_read: false })

describe('hr leave bell rows', () => {
  it('words the decision in Arabic and English with the leave dates', () => {
    expect(hrBellTitle(row('hr.leave_approved'), translator(arHr))).toBe('تم اعتماد طلب إجازتك (2026-11-02 - 2026-11-03)')
    expect(hrBellTitle(row('hr.leave_refused'), translator(arHr))).toBe('تم رفض طلب إجازتك (2026-11-02 - 2026-11-03)')
    expect(hrBellTitle(row('hr.leave_approved'), translator(enHr))).toBe('Your leave request (2026-11-02 - 2026-11-03) was approved')
    expect(hrBellTitle(row('hr.leave_refused'), translator(enHr))).toBe('Your leave request (2026-11-02 - 2026-11-03) was refused')
  })

  it('words a request awaiting approval with the employee and dates and opens the HR decision page', () => {
    const waiting = (kind: string) => ({ ...row(kind), title: 'Sara: 2026-11-02 - 2026-11-03' })
    const first = waiting('hr.leave_awaits_first_approval')
    const final = waiting('hr.leave_awaits_final_approval')
    expect(hrBellTitle(first, translator(arHr))).toBe('طلب إجازة بانتظار اعتمادك الأول (Sara: 2026-11-02 - 2026-11-03)')
    expect(hrBellTitle(final, translator(arHr))).toBe('طلب إجازة بانتظار اعتمادك النهائي (Sara: 2026-11-02 - 2026-11-03)')
    expect(hrBellTitle(first, translator(enHr))).toBe('A leave request (Sara: 2026-11-02 - 2026-11-03) is waiting for your first approval')
    expect(hrBellTitle(final, translator(enHr))).toBe('A leave request (Sara: 2026-11-02 - 2026-11-03) is waiting for your final approval')
    expect(hrBellHref(first)).toBe('/hr/leave/7')
    expect(hrBellHref(final)).toBe('/hr/leave/7')
  })

  it('words an onboarding step with its summary and opens the own tasks page', () => {
    const step = { id: 2, kind: 'hr.onboarding_step', run_id: 5, title: 'Sign the contract', created_at: '2026-10-31T09:00:00Z', is_read: false }
    expect(hrBellTitle(step, translator(arHr))).toBe('تم إسناد خطوة تهيئة إليك: Sign the contract')
    expect(hrBellTitle(step, translator(enHr))).toBe('An onboarding step was assigned to you: Sign the contract')
    expect(hrBellHref(step)).toBe('/account/onboarding')
    expect(canReachPath({ capabilities: ['hr.employees.read', 'hr.leave.read'], platform: { readable_features: ['hr.enabled', 'hr.onboarding'], writable_features: [] } }, '/account/onboarding')).toBe(true)
  })

  it('words a warning with its type only, never the reason, and opens the own warnings page', () => {
    const issued = { id: 3, kind: 'hr.warning_issued', warning_id: 9, title: 'Written warning', created_at: '2026-11-01T09:00:00Z', is_read: false }
    expect(hrBellTitle(issued, translator(arHr))).toBe('صدر بحقك إنذار إداري: Written warning')
    expect(hrBellTitle(issued, translator(enHr))).toBe('An administrative warning was issued to you: Written warning')
    expect(hrBellHref(issued)).toBe('/account/warnings')
    expect(canReachPath({ capabilities: ['hr.employees.read'], platform: { readable_features: ['hr.enabled', 'hr.warnings'], writable_features: [] } }, '/account/warnings')).toBe(true)
    expect(canReachPath({ capabilities: ['hr.employees.read'], platform: { readable_features: ['hr.enabled'], writable_features: [] } }, '/account/warnings')).toBe(false)
  })

  it('words an expiring plan with its name only and opens the plan record', () => {
    const expiring = { id: 4, kind: 'hr.insurance_plan_expiring', plan_id: 3, title: 'Gold 2026', created_at: '2026-11-01T09:00:00Z', is_read: false }
    expect(hrBellTitle(expiring, translator(arHr))).toBe('خطة التأمين «Gold 2026» توشك على الانتهاء')
    expect(hrBellTitle(expiring, translator(enHr))).toBe('The insurance plan "Gold 2026" is about to expire')
    expect(hrBellHref(expiring)).toBe('/hr/insurance/plans/3')
    expect(hrBellHref({ kind: 'hr.insurance_plan_expiring' })).toBe('/hr/insurance')
  })

  it('a shift request row opens /hr/shifts/requests/<request_id> and is worded with the employee\'s name', () => {
    const asked = { id: 6, kind: 'hr.shift_change_requested', request_id: 12, title: 'Noura', created_at: '2026-10-29T09:00:00Z', is_read: false }
    expect(hrBellTitle(asked, translator(arHr))).toBe('طلب تغيير دوام Noura')
    expect(hrBellTitle(asked, translator(enHr))).toBe('Schedule change requested for Noura')
    expect(hrBellHref(asked)).toBe('/hr/shifts/requests/12')
    expect(canReachPath({ capabilities: ['hr.employees.read', 'hr.shifts.read'], platform: { readable_features: ['hr.enabled', 'hr.shifts'], writable_features: [] } }, '/hr/shifts/requests/12')).toBe(true)
  })

  it('a decided shift request row tells the outcome, with the reason of a rejection, and opens the request', () => {
    const decided = { id: 8, kind: 'hr.shift_request_decided', request_id: 12, title: 'Noura', outcome: 'applied', reason: null, created_at: '2026-10-29T09:00:00Z', is_read: false }
    const refused = { ...decided, outcome: 'rejected', reason: 'no cover' }
    expect(hrBellTitle(decided, translator(arHr))).toBe('طُبّق طلب تغيير دوام Noura')
    expect(hrBellTitle(decided, translator(enHr))).toBe('Schedule change applied for Noura')
    expect(hrBellTitle(refused, translator(arHr))).toBe('رُفض طلب تغيير دوام Noura: no cover')
    expect(hrBellTitle(refused, translator(enHr))).toBe('Schedule change rejected for Noura: no cover')
    expect(hrBellHref(decided)).toBe('/hr/shifts/requests/12')
  })

  it('falls back to the plain title for a row that breaks the contract', () => {
    expect(hrBellTitle({ ...row('hr.leave_approved'), leave_id: 'x' }, translator(enHr))).toBe('2026-11-02 - 2026-11-03')
  })

  it('opens the leave request page and is declared by the manifest', () => {
    expect(hrBellHref(row('hr.leave_approved'))).toBe('/account/leave/7')
    // The row goes to the requester, who may hold only the self-service leave capabilities.
    expect(canReachPath({ capabilities: ['hr.employees.read', 'hr.leave.read', 'hr.leave.request'] }, '/account/leave/7')).toBe(true)
    expect(canReachPath({ capabilities: ['hr.employees.read', 'hr.leave.read', 'hr.leave.request'] }, '/hr/leave/7')).toBe(true)
    expect(canReachPath({ capabilities: ['hr.employees.read', 'hr.leave.read', 'hr.leave.request'] }, '/hr/leave')).toBe(false)
    expect(hrBellHref({ kind: 'hr.leave_approved' })).toBeNull()
    // A custom role with only hr.employees.read still gets the bell for its own warnings.
    expect(manifest.bell?.capabilities).toEqual(['hr.employees.read'])
    expect(manifest.bell?.kinds?.map(kind => kind.kind)).toEqual(['hr.leave_approved', 'hr.leave_refused', 'hr.leave_awaits_first_approval', 'hr.leave_awaits_final_approval', 'hr.onboarding_step', 'hr.warning_issued', 'hr.insurance_plan_expiring', 'hr.shift_change_requested', 'hr.shift_request_decided'])
  })
})
