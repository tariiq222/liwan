import { appSummary } from '../appSummary'

export const helpdeskSummary = appSummary(['helpdesk', 'summary'], async (api) => (await import('./summaryLoaders')).loadHelpdeskSummary(api))
