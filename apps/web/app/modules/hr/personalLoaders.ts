import { HrEmployeeSchema, HrEquipmentListSchema, HrInsuranceOwnListSchema, HrLeaveBalanceListSchema, HrLeaveListSchema, HrMyPayslipListSchema, HrOwnOnboardingStepListSchema, HrShiftAssignmentListSchema, HrShiftSettingsSchema, HrWarningListSchema } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { AppPersonalEntry, AppPersonalSummary, AppSearchApi } from '../types'

type Translate = (key: string, params?: Record<string, unknown>) => string

const profile = (api: AppSearchApi) => api('/api/v1/hr/me', { schema: HrEmployeeSchema.nullable() })

const missingEmployee = (t: Translate): AppPersonalSummary => ({ caption: t('hr.self.noEmployeeHint') })

export const loadHrProfile: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  const employee = await profile(api)
  return employee ? { value: employee.name, caption: [employee.job_title, employee.department?.name].filter(Boolean).join(' · ') } : missingEmployee(t)
}

export const loadHrOnboarding: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  const steps = await api('/api/v1/hr/self/onboarding-steps', { schema: HrOwnOnboardingStepListSchema })
  return { value: String(steps.total), caption: t('hr.self.openOnboardingSteps'), rows: steps.items.slice(0, 3).map(step => ({ id: step.id, label: step.summary, to: '/account/onboarding', caption: formatDate(step.date_deadline) })) }
}

export const loadHrLeave: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const [balances, requests] = await Promise.all([
    api('/api/v1/hr/leave/balances', { schema: HrLeaveBalanceListSchema }),
    api('/api/v1/hr/leave/requests', { query: { mine: '1', limit: 3, offset: 0 }, schema: HrLeaveListSchema }),
  ])
  return {
    caption: balances.items.length ? balances.items.map(balance => t('hr.self.balance', { name: balance.leave_type.name, days: balance.remaining, count: balance.remaining })).join(' · ') : t('hr.leave.noBalances'),
    rows: requests.items.map(leave => ({ id: leave.id, label: leave.leave_type.name, to: `/account/leave/${leave.id}`, caption: t(`hr.leave.state.${leave.state}`) })),
  }
}

export const loadHrPay: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const slips = await api('/api/v1/hr/payroll/payslips/mine', { schema: HrMyPayslipListSchema })
  return { value: String(slips.total), caption: t('hr.self.approvedPayslips'), rows: slips.items.slice(0, 2).map(slip => ({ id: slip.id, label: slip.month, to: `/account/pay/${slip.id}` })) }
}

export const loadHrAssets: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const assets = await api('/api/v1/hr/assets/me', { schema: HrEquipmentListSchema })
  return { value: String(assets.total), caption: t('hr.self.assetsDesc'), rows: assets.items.slice(0, 3).map(asset => ({ id: asset.id, label: asset.name, to: '/account/assets', caption: asset.serial_no || undefined })) }
}

export const loadHrWarnings: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const warnings = await api('/api/v1/hr/warnings/me', { query: { limit: 3 }, schema: HrWarningListSchema })
  return { value: String(warnings.total), caption: t('hr.self.warningsDesc'), rows: warnings.items.map(warning => ({ id: warning.id, label: warning.type.name, to: '/account/warnings', caption: t(`hrWarnings.state.${warning.state}`) })) }
}

export const loadHrInsurance: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const cover = await api('/api/v1/hr/insurance/me', { query: { limit: 3 }, schema: HrInsuranceOwnListSchema })
  return { value: String(cover.total), caption: t('hr.self.insuranceDesc'), rows: cover.items.map(enrollment => ({ id: enrollment.id, label: enrollment.plan.name, to: '/account/insurance', caption: t(`hrInsurance.enrollmentState.${enrollment.state}`) })) }
}

export const loadHrSchedule: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  if (!await profile(api)) return missingEmployee(t)
  const [assignments, settings] = await Promise.all([
    api('/api/v1/hr/shifts/me', { schema: HrShiftAssignmentListSchema }),
    api('/api/v1/hr/shifts/settings', { query: { mine: '1' }, schema: HrShiftSettingsSchema }),
  ])
  const today = settings.today
  const upcoming = assignments.items.filter(item => !item.date_end || item.date_end >= today).sort((a, b) => (a.date_start ?? '').localeCompare(b.date_start ?? ''))
  return { caption: upcoming.length ? t('hr.self.scheduleDesc') : t('hrShifts.emptyMine'), rows: upcoming.slice(0, 3).map(item => ({ id: item.id, label: item.schedule.name, to: '/account/schedule', caption: item.date_start ? formatDate(item.date_start) : t('hrShifts.rangeOpen') })) }
}
