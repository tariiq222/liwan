import type { AppCard } from '../types'
import { projectSummary } from './summary'

const CAPABILITY = 'pmo.projects.read'

/** The headline counts of the projects dashboard: every project, and those that need attention. */
export const projectsAppCard: AppCard = {
  category: 'team',
  plan: 'addon',
  surface: 'indigo',
  figures: [
    { labelKey: 'launcher.figures.projects.count', capability: CAPABILITY, ...projectSummary(response => response.project_count) },
    { labelKey: 'launcher.figures.projects.attention', capability: CAPABILITY, ...projectSummary(response => response.attention_project_count) },
  ],
}
