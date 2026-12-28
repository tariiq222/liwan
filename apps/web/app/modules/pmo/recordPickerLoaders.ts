import { ProjectRefSchema } from '@liwan/contracts'
import { fetchAllRecordOptions } from '../fetchAllRecordOptions'
import type { AppRecordPicker } from '../types'
import { PROJECT_REF_PAGE } from './recordPicker'

export const loadProjectPicker: AppRecordPicker['options'] = async (api, signal) => {
  return fetchAllRecordOptions(
    offset => api('/api/v1/projects', { query: { minimal: 1, limit: PROJECT_REF_PAGE, offset }, schema: ProjectRefSchema.array() }),
    PROJECT_REF_PAGE,
    signal,
  )
}
