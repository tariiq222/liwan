import { appSummary } from '../appSummary'

export const taskSummary = appSummary(['my-tasks', 'summary', { assigned: 'me' }], async (api) => (await import('./summaryLoaders')).loadTaskSummary(api))
