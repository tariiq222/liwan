import type { AppPersonalEntry } from '../types'

export const operationPersonalEntry: AppPersonalEntry = {
  id: 'operations-personal', section: 'requests', labelKey: 'operations.personal.title', descriptionKey: 'operations.personal.description',
  icon: 'i-lucide-files', to: '/account/requests', capability: 'operations.requests.read',
  primaryAction: { id: 'personal-request-new', to: '/account/requests/new', labelKey: 'operations.personal.new', icon: 'i-lucide-plus', capability: 'operations.requests.create' },
  summary: {
    queryKey: ['operations', 'requests', 'summary'],
    load: async (...args) => (await import('./personalLoaders')).loadOperationsPersonal(...args),
  },
}
