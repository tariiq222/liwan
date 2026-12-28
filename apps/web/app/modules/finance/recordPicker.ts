import type { AppRecordPicker } from '../types'
import { financeAnalyticKeys } from './queryKeys'

export const COST_CENTER_PAGE = 200

/** The cost centers (analytic accounts) of the current company another application attaches its records to. */
export const costCenterPicker: AppRecordPicker = {
  kind: 'cost-center',
  capability: 'finance.analytic.read',
  queryKey: financeAnalyticKeys.costCenterOptions,
  options: async (...args) => (await import('./recordPickerLoaders')).loadCostCenterPicker(...args),
}
