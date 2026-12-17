import { describe, expect, it } from 'vitest'
import { bankErrorKey } from '../bankErrors'
import type { FinanceBankAutoReconcile, FinanceBankRuleProposal } from '@liwan/contracts'
import { autoMatchCounts, BATCH_CONFIRM_LIMIT, hasEndDifference, lineState, pendingProposals, reconcilePath, roundMoney, sameMoney, statementPath, statementSummary } from '../bankModel'

const line = (id: number, amount: number, reconciled: boolean) => ({ id, date: '2026-09-01', payment_ref: 'x', partner: null, amount, foreign_currency: null, amount_currency: null, is_reconciled: reconciled, amount_residual: reconciled ? 0 : amount, proposal: null })

describe('bank money', () => {
  it('compares to the cent', () => {
    expect(sameMoney(0.1 + 0.2, 0.3)).toBe(true)
    expect(sameMoney(10, 10.01)).toBe(false)
    expect(roundMoney(-0.001)).toBe(0)
    expect(hasEndDifference({ balance_end: 100, balance_end_real: 100 })).toBe(false)
    expect(hasEndDifference({ balance_end: 100, balance_end_real: 130 })).toBe(true)
  })
})

describe('bank routes', () => {
  it('addresses the statement and the line of a statement', () => {
    expect(statementPath(4)).toBe('/finance/bank/statements/4')
    expect(reconcilePath(4, 12)).toBe('/finance/bank/statements/4/lines/12')
  })
})

describe('the statement summary', () => {
  it('counts and sums the reconciled and the open lines from the statement itself', () => {
    const summary = statementSummary({ lines: [line(1, 100.1, true), line(2, 50.2, true), line(3, -30, false), line(4, 5, false)] })
    expect(summary).toEqual({ reconciledCount: 2, openCount: 2, reconciledAmount: 150.3, openAmount: -25, fullyReconciled: false })
    expect(lineState(line(3, 1, false))).toBe('open')
  })

  it('is fully reconciled only with lines and none open', () => {
    expect(statementSummary({ lines: [line(1, 10, true)] }).fullyReconciled).toBe(true)
    expect(statementSummary({ lines: [] }).fullyReconciled).toBe(false)
  })
})

describe('bank error codes', () => {
  it('explains the reconciliation refusals and leaves the rest to the server message', () => {
    expect(bankErrorKey('not_balanced')).toBe('financeBank.errors.notBalanced')
    expect(bankErrorKey('invalid_state')).toBe('financeBank.errors.invalidState')
    expect(bankErrorKey('boom')).toBeNull()
  })

  it.each([
    ['rules_disabled', 'rulesDisabled'],
    ['rule_inactive', 'ruleInactive'],
    ['invalid_state', 'invalidState'],
    ['conflict', 'conflict'],
    ['period_locked', 'periodLocked'],
    ['not_balanced', 'notBalanced'],
    ['exchange_config_missing', 'exchangeConfigMissing'],
    ['module_disabled', 'moduleDisabled'],
    ['rule_unbalanced', 'ruleUnbalanced'],
  ])('words the %s refusal', (code, key) => {
    expect(bankErrorKey(code)).toBe(`financeBank.errors.${key}`)
  })
})

const proposal: FinanceBankRuleProposal = { id: 5, state: 'pending', rule: { id: 2, name: 'رسوم' }, lines: [], total: 10, company_total: 10, balanced: true }

describe('a line a rule proposed', () => {
  it('is proposed until it is reconciled', () => {
    expect(lineState({ is_reconciled: false, proposal })).toBe('proposed')
    expect(lineState({ is_reconciled: true, proposal })).toBe('reconciled')
    expect(lineState({ is_reconciled: false, proposal: null })).toBe('open')
  })

  it('lists the pending proposals of the open lines', () => {
    const lines = [{ ...line(1, 5, false), proposal }, line(2, 5, false), { ...line(3, 5, true), proposal }]
    expect(pendingProposals(lines).map(item => item.line.id)).toEqual([1])
    expect(BATCH_CONFIRM_LIMIT).toBe(200)
  })
})

describe('the figures of an automatic matching', () => {
  const booking = { rule: { id: 2, name: 'رسوم' }, lines: [], total: 1, company_total: 1, balanced: true }
  it('counts what was matched, proposed and left to a person', () => {
    const result: FinanceBankAutoReconcile = {
      applied: false,
      scope: 'rules_with_review',
      matched: [{ line_id: 1, move_line_id: 9, entry: 'INV/1' }],
      proposed: [{ ...booking, line_id: 2, proposal_id: null }, { ...booking, line_id: 3, proposal_id: null }],
      review: [
        { line_id: 4, reason: 'ambiguous', candidates: [1, 2] },
        { line_id: 5, reason: 'no_match', candidates: [] },
        { line_id: 6, reason: 'rule_unbalanced', candidates: [] },
        { line_id: 7, reason: 'failed', candidates: [], message: 'locked' },
      ],
    }
    expect(autoMatchCounts(result)).toEqual({ matched: 1, proposed: 2, review: 3, unbalanced: 1, failed: 1 })
  })
})
