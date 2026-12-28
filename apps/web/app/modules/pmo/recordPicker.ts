import { projectKeys } from '../../composables/projectKeys'
import type { AppRecordPicker } from '../types'

export const PROJECT_REF_PAGE = 200

/** Projects other applications attach records to or filter by: minimal `{id, name}` refs. */
export const projectPicker: AppRecordPicker = {
  kind: 'project',
  capability: 'pmo.projects.read',
  taskCapability: 'pmo.tasks.create',
  queryKey: projectKeys.minimal,
  options: async (...args) => (await import('./recordPickerLoaders')).loadProjectPicker(...args),
}
