import { OperationRequestListSchema } from '@liwan/contracts'
import type { AppPersonalEntry } from '../types'

export const loadOperationsPersonal: NonNullable<AppPersonalEntry['summary']>['load'] = async (api, t) => {
  const result = await api('/api/v1/operations/requests', { query: { scope: 'mine', purpose: 'employee', limit: 3 }, schema: OperationRequestListSchema })
  const rows = result.items.map(record => ({ id: record.id, label: record.name, caption: t(`operations.states.${record.state}`), to: `/account/requests/${record.id}` }))
  return {
    value: String(result.total), caption: t('operations.personal.description'), rows,
    attention: result.items.filter(record => record.state === 'returned').map(record => ({ id: `own-request-${record.id}`, label: record.name, caption: t('operations.personal.returned'), to: `/account/requests/${record.id}`, tone: 'urgent' as const })),
  }
}
