import {
  HrEmployeeSchema,
  HrEquipmentListSchema,
  HrInsuranceOwnListSchema,
  HrLeaveBalanceListSchema,
  HrLeaveListSchema,
  HrMyPayslipListSchema,
  HrOwnOnboardingStepListSchema,
  HrShiftAssignmentListSchema,
  HrShiftSettingsSchema,
  HrWarningListSchema,
} from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { AppPersonalEntry, AppPersonalSummary, AppSearchApi } from '../types'

type Translate = (key: string, params?: Record<string, unknown>) => string
const profile = (api: AppSearchApi) => api('/api/v1/hr/me', { schema: HrEmployeeSchema.nullable() })
const missingEmployee = (t: Translate): AppPersonalSummary => ({ caption: t('hr.self.noEmployeeHint') })
const requestLeave = { id: 'hr.new-leave', labelKey: 'hr.leave.new', icon: 'i-lucide-calendar-plus' as const, to: '/account/leave/new', capability: 'hr.leave.request' }

/** HR contributes only employee-owned data; the shell never imports HR components or schemas. */
export const hrPersonalEntries: AppPersonalEntry[] = [
  {
    id: 'hr-profile', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.profile', descriptionKey: 'hr.self.profileDesc', icon: 'i-lucide-user-round',
    to: '/account/profile', capability: 'hr.employees.read',
    summary: {
      queryKey: ['hr', 'personal', 'profile'],
      async load(api, t) {
        const employee = await profile(api)
        return employee ? { value: employee.name, caption: [employee.job_title, employee.department?.name].filter(Boolean).join(' · ') } : missingEmployee(t)
      },
    },
  },
  {
    id: 'hr-onboarding', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.onboarding', descriptionKey: 'hr.self.onboardingDesc', icon: 'i-lucide-list-checks',
    to: '/account/onboarding', capability: 'hr.employees.read', feature: 'hr.onboarding',
    summary: {
      queryKey: ['hr', 'onboarding', 'personal'],
      async load(api, t) {
        const steps = await api('/api/v1/hr/self/onboarding-steps', { schema: HrOwnOnboardingStepListSchema })
        return { value: String(steps.total), caption: t('hr.self.openOnboardingSteps'), rows: steps.items.slice(0, 3).map(step => ({ id: step.id, label: step.summary, to: '/account/onboarding', caption: formatDate(step.date_deadline) })) }
      },
    },
  },
  {
    id: 'hr-leave', section: 'leave', servedFromHomeCompany: true, labelKey: 'hr.self.leave', descriptionKey: 'hr.self.leaveDesc', icon: 'i-lucide-calendar-days',
    to: '/account/leave', capability: 'hr.leave.read', feature: 'hr.leave', requiredCapabilities: ['hr.employees.read'], primaryAction: requestLeave,
    summary: {
      queryKey: ['hr', 'leave', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const [balances, requests] = await Promise.all([
          api('/api/v1/hr/leave/balances', { schema: HrLeaveBalanceListSchema }),
          api('/api/v1/hr/leave/requests', { query: { mine: '1', limit: 3, offset: 0 }, schema: HrLeaveListSchema }),
        ])
        return {
          caption: balances.items.length ? balances.items.map(balance => t('hr.self.balance', { name: balance.leave_type.name, days: balance.remaining, count: balance.remaining })).join(' · ') : t('hr.leave.noBalances'),
          rows: requests.items.map(leave => ({ id: leave.id, label: leave.leave_type.name, to: `/account/leave/${leave.id}`, caption: t(`hr.leave.state.${leave.state}`) })),
        }
      },
    },
  },
  {
    id: 'hr-pay', section: 'pay', servedFromHomeCompany: true, labelKey: 'hr.self.pay', descriptionKey: 'hr.self.payDesc', icon: 'i-lucide-receipt',
    to: '/account/pay', capability: 'hr.employees.read', feature: 'hr.payroll',
    summary: {
      queryKey: ['hr', 'payroll', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const slips = await api('/api/v1/hr/payroll/payslips/mine', { schema: HrMyPayslipListSchema })
        return { value: String(slips.total), caption: t('hr.self.approvedPayslips'), rows: slips.items.slice(0, 2).map(slip => ({ id: slip.id, label: slip.month, to: `/account/pay/${slip.id}` })) }
      },
    },
  },
  {
    id: 'hr-assets', section: 'assets', servedFromHomeCompany: true, labelKey: 'hr.self.assets', descriptionKey: 'hr.self.assetsDesc', icon: 'i-lucide-package-check',
    to: '/account/assets', capability: 'hr.employees.read', feature: 'hr.assets',
    summary: {
      queryKey: ['hr', 'assets', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const assets = await api('/api/v1/hr/assets/me', { schema: HrEquipmentListSchema })
        return { value: String(assets.total), caption: t('hr.self.assetsDesc'), rows: assets.items.slice(0, 3).map(asset => ({ id: asset.id, label: asset.name, to: '/account/assets', caption: asset.serial_no || undefined })) }
      },
    },
  },
  {
    id: 'hr-warnings', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.warnings', descriptionKey: 'hr.self.warningsDesc', icon: 'i-lucide-triangle-alert',
    to: '/account/warnings', capability: 'hr.employees.read', feature: 'hr.warnings',
    summary: {
      queryKey: ['hr', 'warnings', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const warnings = await api('/api/v1/hr/warnings/me', { query: { limit: 3 }, schema: HrWarningListSchema })
        return { value: String(warnings.total), caption: t('hr.self.warningsDesc'), rows: warnings.items.map(warning => ({ id: warning.id, label: warning.type.name, to: '/account/warnings', caption: t(`hrWarnings.state.${warning.state}`) })) }
      },
    },
  },
  {
    id: 'hr-insurance', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.insurance', descriptionKey: 'hr.self.insuranceDesc', icon: 'i-lucide-heart-pulse',
    to: '/account/insurance', capability: 'hr.employees.read', feature: 'hr.insurance',
    summary: {
      queryKey: ['hr', 'insurance', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const cover = await api('/api/v1/hr/insurance/me', { query: { limit: 3 }, schema: HrInsuranceOwnListSchema })
        return { value: String(cover.total), caption: t('hr.self.insuranceDesc'), rows: cover.items.map(enrollment => ({ id: enrollment.id, label: enrollment.plan.name, to: '/account/insurance', caption: t(`hrInsurance.enrollmentState.${enrollment.state}`) })) }
      },
    },
  },
  {
    id: 'hr-schedule', section: 'schedule', servedFromHomeCompany: true, labelKey: 'hr.self.schedule', descriptionKey: 'hr.self.scheduleDesc', icon: 'i-lucide-calendar-clock',
    to: '/account/schedule', capability: 'hr.employees.read', feature: 'hr.shifts',
    summary: {
      queryKey: ['hr', 'shifts', 'personal'],
      async load(api, t) {
        if (!await profile(api)) return missingEmployee(t)
        const [assignments, settings] = await Promise.all([
          api('/api/v1/hr/shifts/me', { schema: HrShiftAssignmentListSchema }),
          api('/api/v1/hr/shifts/settings', { query: { mine: '1' }, schema: HrShiftSettingsSchema }),
        ])
        const today = settings.today
        const upcoming = assignments.items.filter(item => !item.date_end || item.date_end >= today).sort((a, b) => (a.date_start ?? '').localeCompare(b.date_start ?? ''))
        return { caption: upcoming.length ? t('hr.self.scheduleDesc') : t('hrShifts.emptyMine'), rows: upcoming.slice(0, 3).map(item => ({ id: item.id, label: item.schedule.name, to: '/account/schedule', caption: item.date_start ? formatDate(item.date_start) : t('hrShifts.rangeOpen') })) }
      },
    },
  },
]
