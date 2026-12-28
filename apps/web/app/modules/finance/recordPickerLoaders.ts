import { FinanceAnalyticAccountListSchema } from '@liwan/contracts'
import { fetchAllRecordOptions } from '../fetchAllRecordOptions'
import type { AppRecordPicker } from '../types'
import { COST_CENTER_PAGE } from './recordPicker'

export const loadCostCenterPicker: AppRecordPicker['options'] = async (api, signal) => {
  return fetchAllRecordOptions(
    async (offset) => {
      const page = await api('/api/v1/finance/analytic-accounts', { query: { limit: COST_CENTER_PAGE, offset }, schema: FinanceAnalyticAccountListSchema })
      return page.items.map(account => ({ id: account.id, name: account.code ? `${account.code} · ${account.name}` : account.name }))
    },
    COST_CENTER_PAGE,
    signal,
  )
}
