import { OperationRequestListSchema } from '@liwan/contracts'
import { operationRequestListParams } from '../../composables/operations/useOperations'
import type { AppSidebarCounts } from '../types'

export const loadRequestCounts: AppSidebarCounts['load'] = async (api) => {
  const [mine, pending] = await Promise.all([
    api('/api/v1/operations/requests', { query: { ...operationRequestListParams('mine', false), limit: 1 }, schema: OperationRequestListSchema }),
    api('/api/v1/operations/requests', { query: { ...operationRequestListParams('pending', false), limit: 1 }, schema: OperationRequestListSchema }),
  ])
  return { 'operation-mine': mine.total, 'operation-pending': pending.total }
}

export const loadMonitoringCount: AppSidebarCounts['load'] = async (api) => {
  const monitoring = await api('/api/v1/operations/requests', { query: { ...operationRequestListParams('monitoring', false), limit: 1 }, schema: OperationRequestListSchema })
  return { 'operation-monitoring': monitoring.total }
}
