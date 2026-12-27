import { taskSummary } from './summary'
import type { AppCoreCount } from '../types'

/** The badge of «أعمالي» in the core-app row and the phone tab bar: the open count of the personal task summary. */
export const tasksCoreCount: AppCoreCount = {
  id: 'tasks',
  capability: 'tasks.tasks.read',
  to: '/my-tasks',
  ...taskSummary(response => response.open),
}
