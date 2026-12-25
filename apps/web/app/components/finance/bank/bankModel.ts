import type { FinanceBankAutoReconcile, FinanceBankLine, FinanceBankStatement, FinanceBankStatementDetail } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export const BANK_STATEMENTS_PATH = '/finance/bank/statements'
export const statementPath = (statementId: number) => `${BANK_STATEMENTS_PATH}/${statementId}`
export const reconcilePath = (statementId: number, lineId: number) => `${statementPath(statementId)}/lines/${lineId}`

export type BankLineState = 'reconciled' | 'proposed' | 'open'

export const BANK_LINE_TONE: Record<BankLineState, StatusTone> = {
  reconciled: 'success',
  proposed: 'info',
  open: 'warning',
}

export const lineState = (line: Pick<FinanceBankLine, 'is_reconciled' | 'proposal'>): BankLineState =>
  line.is_reconciled ? 'reconciled' : line.proposal ? 'proposed' : 'open'

/** The proposals still waiting for a person, with the line each belongs to. */
export const pendingProposals = (lines: readonly FinanceBankLine[]) => lines.flatMap(line => (!line.is_reconciled && line.proposal ? [{ line, proposal: line.proposal }] : []))

/** The most proposals one batch confirmation takes (the contract's limit). */
export const BATCH_CONFIRM_LIMIT = 200

export interface BatchPlan {
  /** The proposals one request confirms: those whose rule still clears the line, at most the limit. */
  ids: number[]
  /** The pending proposals the statement holds. */
  pending: number
  /** Left out because the rule no longer clears the line: a person opens the line to review it. */
  unbalanced: number
  /** Left out because vendor withholding refuses the rule's lines (`refusal`): a person opens the line to see why. */
  withholding: number
  /** Whole proposals beyond the limit: they stay pending, to confirm in another round. */
  rest: number
}

/** What confirming every pending proposal of a statement together does, and what it leaves for later. */
export function batchPlan(lines: readonly FinanceBankLine[]): BatchPlan {
  const all = pendingProposals(lines)
  const clearing = all.filter(item => item.proposal.balanced)
  const withholding = all.filter(item => !item.proposal.balanced && item.proposal.refusal).length
  const ids = clearing.slice(0, BATCH_CONFIRM_LIMIT).map(item => item.proposal.id)
  return { ids, pending: all.length, unbalanced: all.length - clearing.length - withholding, withholding, rest: clearing.length - ids.length }
}

export interface AutoMatchCounts {
  matched: number
  proposed: number
  /** Lines left to a person: several candidates, none, or a rule that does not clear them. */
  review: number
  unbalanced: number
  /** Lines refused for a locked period or the matching time: running again may settle them. */
  failed: number
  /** Lines vendor withholding refused (a bill or a rule that would pay a non-resident vendor without one): they need a person. */
  withholding: number
  /** Lines whose item belongs to an invoice in a journal of the parent company: its finance staff match them, no rerun does. */
  parentJournal: number
}

const refusedForWithholding = (item: FinanceBankAutoReconcile['review'][number]) => item.reason === 'failed' && !!item.code?.startsWith('withholding_')
const refusedForParentJournal = (item: FinanceBankAutoReconcile['review'][number]) => item.reason === 'failed' && item.code === 'parent_journal'

/** The figures of an auto-reconcile answer: what it matched, what rules proposed and what is left to a person. */
export function autoMatchCounts(result: FinanceBankAutoReconcile): AutoMatchCounts {
  const withholding = result.review.filter(refusedForWithholding).length
  const parentJournal = result.review.filter(refusedForParentJournal).length
  const failed = result.review.filter(item => item.reason === 'failed').length - withholding - parentJournal
  return {
    matched: result.matched.length,
    proposed: result.proposed.length,
    review: result.review.length - failed,
    unbalanced: result.review.filter(item => item.reason === 'rule_unbalanced').length,
    failed,
    withholding,
    parentJournal,
  }
}

/** Money is compared to the cent: floating-point sums of two-decimal amounts never differ by more than half of it. */
const HALF_CENT = 0.005
export const sameMoney = (a: number, b: number) => Math.abs(a - b) < HALF_CENT
export const roundMoney = (value: number) => Math.round((value + Number.EPSILON) * 100) / 100 + 0

/** The statement's computed ending balance is not the one the bank printed. */
export const hasEndDifference = (statement: Pick<FinanceBankStatement, 'balance_end' | 'balance_end_real'>) =>
  !sameMoney(statement.balance_end, statement.balance_end_real)

export interface StatementSummary {
  reconciledCount: number
  openCount: number
  /** What the reconciled lines moved. */
  reconciledAmount: number
  /** What is still to reconcile on the open lines, in the journal's currency. */
  openAmount: number
  /** Open lines paid in another currency and partly reconciled: what is left of them is in that currency, so `openAmount` leaves them out. */
  openOtherCurrency: number
  fullyReconciled: boolean
}

/**
 * What is left of an open line in the journal's currency, or null when it cannot be told without a conversion: a line paid in
 * another currency has its remainder in that currency, and only while it is untouched is the whole line (its own amount) still open.
 */
function openInJournalCurrency(line: FinanceBankLine): number | null {
  if (!line.foreign_currency) return line.amount_residual
  return sameMoney(line.amount_residual, line.amount_currency ?? 0) ? line.amount : null
}

/** The figures of one statement, from its own lines (the detail payload carries every line). */
export function statementSummary(statement: Pick<FinanceBankStatementDetail, 'lines'>): StatementSummary {
  const reconciled = statement.lines.filter(line => line.is_reconciled)
  const open = statement.lines.filter(line => !line.is_reconciled)
  const remainders = open.map(openInJournalCurrency)
  return {
    reconciledCount: reconciled.length,
    openCount: open.length,
    reconciledAmount: roundMoney(reconciled.reduce((sum, line) => sum + line.amount, 0)),
    openAmount: roundMoney(remainders.reduce<number>((sum, value) => sum + (value ?? 0), 0)),
    openOtherCurrency: remainders.filter(value => value === null).length,
    fullyReconciled: statement.lines.length > 0 && open.length === 0,
  }
}
