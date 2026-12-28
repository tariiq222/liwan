import { describe, expect, it } from 'vitest'
import { bankErrorKey, proposalErrorKey } from '../bankErrors'
import type { FinanceBankAutoReconcile, FinanceBankLine, FinanceBankRuleProposal } from '@liwan/contracts'
import { autoMatchCounts, batchPlan, BATCH_CONFIRM_LIMIT, hasEndDifference, lineState, pendingProposals, reconcilePath, roundMoney, sameMoney, statementPath, statementSummary } from '../bankModel'

const line = (id: number, amount: number, reconciled: boolean): FinanceBankLine => ({ id, date: '2026-09-01', payment_ref: 'x', partner: null, amount, foreign_currency: null, amount_currency: null, is_reconciled: reconciled, amount_residual: reconciled ? 0 : amount, proposal: null })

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
    expect(summary).toEqual({ reconciledCount: 2, openCount: 2, reconciledAmount: 150.3, openAmount: -25, openOtherCurrency: 0, fullyReconciled: false })
    expect(lineState(line(3, 1, false))).toBe('open')
  })

  it('adds the open lines in the journal currency only, never a foreign remainder to a journal amount', () => {
    // SAR journal: a plain open line, an untouched USD line (its whole 375 SAR is open) and a USD line half reconciled (50 USD left).
    const untouched = { ...line(2, 375, false), foreign_currency: 'USD', amount_currency: 100, amount_residual: 100 }
    const partly = { ...line(3, 375, false), foreign_currency: 'USD', amount_currency: 100, amount_residual: 50 }
    const summary = statementSummary({ lines: [line(1, 10, false), untouched, partly] })
    expect(summary.openAmount).toBe(385)
    expect(summary.openOtherCurrency).toBe(1)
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
    expect(bankErrorKey('withholding_required')).toBe('financeBank.errors.withholdingRequired')
    expect(bankErrorKey('withholding_bill_first')).toBe('financeBank.errors.withholdingBillFirst')
    expect(bankErrorKey('withholding_registration_required')).toBe('financeBank.errors.withholdingRegistrationRequired')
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
    ['time_spent', 'timeSpent'],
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

describe('confirming every pending proposal together', () => {
  const pending = (id: number, balanced = true): FinanceBankLine => ({ ...line(id, -5, false), proposal: { ...proposal, id: 1000 + id, balanced } })

  it('takes every balanced proposal when they fit one request', () => {
    expect(batchPlan([pending(1), pending(2), line(3, 5, false)])).toEqual({ ids: [1001, 1002], pending: 2, unbalanced: 0, withholding: 0, rest: 0 })
  })

  it('counts the proposals left out because their rule no longer clears the line', () => {
    expect(batchPlan([pending(1), pending(2, false), pending(3, false)])).toEqual({ ids: [1001], pending: 3, unbalanced: 2, withholding: 0, rest: 0 })
  })

  it('counts apart a proposal vendor withholding refuses, never as a rule that no longer clears the line', () => {
    const refused: FinanceBankLine = { ...line(4, -5, false), proposal: { ...proposal, id: 1004, balanced: false, lines: [], refusal: 'withholding_bill_first' } }
    expect(batchPlan([pending(1), pending(2, false), refused])).toEqual({ ids: [1001], pending: 3, unbalanced: 1, withholding: 1, rest: 0 })
  })

  it('stops at the limit of one request and says how many wait for another round', () => {
    const lines = Array.from({ length: 260 }, (_, index) => pending(index + 1))
    const plan = batchPlan([...lines, pending(300, false)])
    expect(plan.ids).toHaveLength(BATCH_CONFIRM_LIMIT)
    expect(plan.ids[0]).toBe(1001)
    expect(plan).toMatchObject({ pending: 261, unbalanced: 1, rest: 60 })
  })
})

describe('a refused decision on a proposal', () => {
  it('explains a proposal that is gone, and leaves other refusals to the usual words', () => {
    expect(proposalErrorKey('invalid')).toBe('financeBank.errors.proposalStale')
    expect(proposalErrorKey('conflict')).toBe('financeBank.errors.conflict')
    expect(proposalErrorKey('boom')).toBeNull()
    expect(bankErrorKey('invalid')).toBeNull()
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
        { line_id: 7, reason: 'failed', candidates: [], message: 'locked', code: 'period_locked' },
        { line_id: 8, reason: 'failed', candidates: [11], message: 'register the bill', code: 'withholding_registration_required' },
        { line_id: 9, reason: 'failed', candidates: [12], message: 'ask the parent company', code: 'parent_journal' },
      ],
    }
    // A line vendor withholding or a parent journal refused needs a person, not another run: each counts apart from the failed ones.
    expect(autoMatchCounts(result)).toEqual({ matched: 1, proposed: 2, review: 5, unbalanced: 1, failed: 1, withholding: 1, parentJournal: 1 })
  })
})
