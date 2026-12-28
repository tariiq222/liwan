import { appSummary } from '../appSummary'

export const crmSummary = appSummary(['crm', 'dashboard'], async (api) => (await import('./summaryLoaders')).loadCrmSummary(api))
