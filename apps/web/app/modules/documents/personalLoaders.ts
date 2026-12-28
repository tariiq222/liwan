import { DocumentListSchema, HrEmployeeSchema } from '@liwan/contracts'
import type { AppPersonalEntry } from '../types'

export const loadDocuments: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  const employee = await api('/api/v1/hr/me', { schema: HrEmployeeSchema.nullable() })
  if (!employee) return { caption: t('documents.personal.noEmployee') }
  const result = await api('/api/v1/documents/employee/me', { query: { limit: 3 }, schema: DocumentListSchema })
  return { value: String(result.total), rows: result.items.map(item => ({ id: item.id, label: item.name, to: `/account/documents/${item.id}` })) }
}
