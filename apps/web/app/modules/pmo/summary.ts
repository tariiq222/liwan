import { appSummary } from '../appSummary'

export const projectSummary = appSummary(['projects', 'summary'], async (api) => (await import('./summaryLoaders')).loadProjectSummary(api))
