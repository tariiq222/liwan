import type { AnalyticAccountParams, AnalyticLineParams } from '../../components/finance/analytic/analyticParams'

export const financeAnalyticKeys = {
  all: ['finance', 'analytic'] as const,
  plans: ['finance', 'analytic', 'plans'] as const,
  plan: (id: number) => ['finance', 'analytic', 'plans', id] as const,
  costCenterOptions: ['finance', 'analytic', 'cost-center-options'] as const,
  accounts: (params: AnalyticAccountParams) => ['finance', 'analytic', 'accounts', params] as const,
  account: (id: number) => ['finance', 'analytic', 'accounts', 'item', id] as const,
  lines: (params: AnalyticLineParams) => ['finance', 'reports', 'analytic', 'lines', params] as const,
}
