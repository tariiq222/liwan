import type { FinanceAnalyticDistributionInput, FinanceAnalyticShare } from '@liwan/contracts'

export interface AssetAnalyticShareDraft {
  accountId: number
  label: string
  percent: string
}

export function assetAnalyticShares(shares: readonly FinanceAnalyticShare[]): AssetAnalyticShareDraft[] {
  return shares.map(({ account, percent }) => ({ accountId: account.id, label: account.name, percent: String(percent) }))
}

export const validAssetShare = (percent: string) => Number(percent) > 0 && Number(percent) <= 100

export function assetAnalyticDistribution(shares: readonly AssetAnalyticShareDraft[]): FinanceAnalyticDistributionInput {
  return Object.fromEntries(shares.map(share => [share.accountId, Number(share.percent)]))
}

export function changedAssetAnalyticDistribution(shares: readonly AssetAnalyticShareDraft[], initial: readonly AssetAnalyticShareDraft[]) {
  const current = assetAnalyticDistribution(shares)
  return JSON.stringify(current) !== JSON.stringify(assetAnalyticDistribution(initial)) ? { analytic_distribution: current } : {}
}
