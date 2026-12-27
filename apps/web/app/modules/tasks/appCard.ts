import type { AppCard } from '../types'
import { taskSummary } from './summary'

const CAPABILITY = 'tasks.tasks.read'

/** My open and overdue tasks, from the counts the personal task list already shows. */
export const tasksAppCard: AppCard = {
  category: 'team',
  plan: 'included',
  surface: 'lav',
  figures: [
    { labelKey: 'launcher.figures.tasks.open', capability: CAPABILITY, ...taskSummary(response => response.open) },
    { labelKey: 'launcher.figures.tasks.overdue', capability: CAPABILITY, ...taskSummary(response => response.overdue) },
  ],
}
