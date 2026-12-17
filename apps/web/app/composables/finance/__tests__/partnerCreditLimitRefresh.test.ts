import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { financePartnerCreditLimitKeys } from '../useFinancePartnerCreditLimit'
import { useFinanceChequeBounce, useFinanceChequeDepositAction } from '../useFinanceCheques'
import { useReconcileFinanceBankLine } from '../useFinanceBank'

// The partner credit page shows the uncollected cheque amount: a deposit, a return or a match at the bank moves it.
async function runMutation(mutation: () => { mutateAsync: (input: never) => Promise<unknown> }, input: unknown) {
  const client = new QueryClient()
  const key = financePartnerCreditLimitKeys.detail(13, null)
  client.setQueryData(key, { partner_id: 13 })
  const app = createSSRApp({
    async setup() {
      await mutation().mutateAsync(input as never)
      return () => null
    },
  }).use(VueQueryPlugin, { queryClient: client })
  await renderToString(app)
  const invalidated = client.getQueryState(key)?.isInvalidated
  client.clear()
  return invalidated
}

describe('partner credit limit refresh', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('refreshes the credit figure after a cheque return, a deposit action and a bank reconciliation', async () => {
    vi.stubGlobal('useApi', () => ({ $api: vi.fn().mockResolvedValue({}) }))
    expect(await runMutation(useFinanceChequeBounce, { id: 1, body: { bounce_date: '2026-12-01', reason: 'x' } })).toBe(true)
    expect(await runMutation(useFinanceChequeDepositAction, { id: 1, action: 'validate' })).toBe(true)
    expect(await runMutation(useReconcileFinanceBankLine, { lineId: 1, body: {} })).toBe(true)
  })
})
