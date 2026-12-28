import type { AppPersonalEntry } from '../types'

const requestLeave = { id: 'hr.new-leave', labelKey: 'hr.leave.new', icon: 'i-lucide-calendar-plus' as const, to: '/account/leave/new', capability: 'hr.leave.request' }

/** HR contributes only employee-owned data; the shell never imports HR components or schemas. */
export const hrPersonalEntries: AppPersonalEntry[] = [
  {
    id: 'hr-profile', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.profile', descriptionKey: 'hr.self.profileDesc', icon: 'i-lucide-user-round',
    to: '/account/profile', capability: 'hr.employees.read',
    summary: {
      queryKey: ['hr', 'personal', 'profile'],
      load: async (...args) => (await import('./personalLoaders')).loadHrProfile(...args),
    },
  },
  {
    id: 'hr-onboarding', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.onboarding', descriptionKey: 'hr.self.onboardingDesc', icon: 'i-lucide-list-checks',
    to: '/account/onboarding', capability: 'hr.employees.read', feature: 'hr.onboarding',
    summary: {
      queryKey: ['hr', 'onboarding', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrOnboarding(...args),
    },
  },
  {
    id: 'hr-leave', section: 'leave', servedFromHomeCompany: true, labelKey: 'hr.self.leave', descriptionKey: 'hr.self.leaveDesc', icon: 'i-lucide-calendar-days',
    to: '/account/leave', capability: 'hr.leave.read', feature: 'hr.leave', requiredCapabilities: ['hr.employees.read'], primaryAction: requestLeave,
    summary: {
      queryKey: ['hr', 'leave', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrLeave(...args),
    },
  },
  {
    id: 'hr-pay', section: 'pay', servedFromHomeCompany: true, labelKey: 'hr.self.pay', descriptionKey: 'hr.self.payDesc', icon: 'i-lucide-receipt',
    to: '/account/pay', capability: 'hr.employees.read', feature: 'hr.payroll',
    summary: {
      queryKey: ['hr', 'payroll', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrPay(...args),
    },
  },
  {
    id: 'hr-assets', section: 'assets', servedFromHomeCompany: true, labelKey: 'hr.self.assets', descriptionKey: 'hr.self.assetsDesc', icon: 'i-lucide-package-check',
    to: '/account/assets', capability: 'hr.employees.read', feature: 'hr.assets',
    summary: {
      queryKey: ['hr', 'assets', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrAssets(...args),
    },
  },
  {
    id: 'hr-warnings', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.warnings', descriptionKey: 'hr.self.warningsDesc', icon: 'i-lucide-triangle-alert',
    to: '/account/warnings', capability: 'hr.employees.read', feature: 'hr.warnings',
    summary: {
      queryKey: ['hr', 'warnings', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrWarnings(...args),
    },
  },
  {
    id: 'hr-insurance', section: 'profile', servedFromHomeCompany: true, labelKey: 'hr.self.insurance', descriptionKey: 'hr.self.insuranceDesc', icon: 'i-lucide-heart-pulse',
    to: '/account/insurance', capability: 'hr.employees.read', feature: 'hr.insurance',
    summary: {
      queryKey: ['hr', 'insurance', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrInsurance(...args),
    },
  },
  {
    id: 'hr-schedule', section: 'schedule', servedFromHomeCompany: true, labelKey: 'hr.self.schedule', descriptionKey: 'hr.self.scheduleDesc', icon: 'i-lucide-calendar-clock',
    to: '/account/schedule', capability: 'hr.employees.read', feature: 'hr.shifts',
    summary: {
      queryKey: ['hr', 'shifts', 'personal'],
      load: async (...args) => (await import('./personalLoaders')).loadHrSchedule(...args),
    },
  },
]
