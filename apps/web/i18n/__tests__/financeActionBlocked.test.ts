import { describe, expect, it } from 'vitest'
import { FinanceActionBlockReasonSchema } from '@liwan/contracts'
import arFinance from '../locales/ar/finance.json'
import enFinance from '../locales/en/finance.json'

describe('finance.actionBlocked translations', () => {
  it('covers every FinanceActionBlockReasonSchema option in both Arabic and English', () => {
    const ar = arFinance.finance.actionBlocked as Record<string, unknown>
    const en = enFinance.finance.actionBlocked as Record<string, unknown>
    for (const reason of FinanceActionBlockReasonSchema.options) {
      expect(typeof ar[reason], `ar finance.actionBlocked.${reason}`).toBe('string')
      expect((ar[reason] as string).trim().length, `ar finance.actionBlocked.${reason}`).toBeGreaterThan(0)
      expect(typeof en[reason], `en finance.actionBlocked.${reason}`).toBe('string')
      expect((en[reason] as string).trim().length, `en finance.actionBlocked.${reason}`).toBeGreaterThan(0)
    }
  })
})
