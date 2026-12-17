import { FinanceBankReconcileSchema, type FinanceAccount, type FinanceBankLine, type FinanceBankReconcile, type FinanceBankReconcilePreview, type FinanceBankStatement, type FinanceReconcileProposal } from '@liwan/contracts'
import { roundMoney, sameMoney } from './bankModel'

/** The leftover of a reconciliation is never booked on these (the server refuses them): receivable, payable and liquidity. */
const NON_WRITE_OFF_TYPES: readonly FinanceAccount['account_type'][] = ['asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card']

export const canWriteOffTo = (account: Pick<FinanceAccount, 'account_type'>) => !NON_WRITE_OFF_TYPES.includes(account.account_type)

/** A reconciliation rule books its lines on the same accounts as a leftover, and never on an off-balance one. */
export const canBookRuleLineTo = (account: Pick<FinanceAccount, 'account_type'>) => canWriteOffTo(account) && account.account_type !== 'off_balance'

/** The ticked ids after one item is ticked (`on`) or cleared, in the order they were ticked. */
export function toggleSelected(selected: readonly number[], id: number, on: boolean): number[] {
  const rest = selected.filter(value => value !== id)
  return on ? [...rest, id] : rest
}

/**
 * The currency a line is reconciled in: the one it was paid in (its foreign currency, else its journal's). The line's remaining
 * amount and what the server says the ticked items settle and leave are in it; the browser converts nothing.
 */
export const lineCurrency = (line: Pick<FinanceBankLine, 'foreign_currency'>, statement: Pick<FinanceBankStatement, 'currency'>) => line.foreign_currency ?? statement.currency

/** The body that asks the server what the ticked items settle, in the order they were ticked; null when none is ticked. */
export const matchBody = (selected: readonly number[]): FinanceBankReconcile | null => selected.length ? { move_line_ids: [...selected] } : null

/**
 * Whether the server's preview leaves something of the line for an account or a rule: in the line's currency or only in the
 * company's (a bank rate that differs from the table's leaves company money with nothing left in the line's currency).
 */
export const leavesSomething = (preview: Pick<FinanceBankReconcilePreview, 'left' | 'left_company'>) => !sameMoney(preview.left, 0) || !sameMoney(preview.left_company, 0)

/** What the ticked items settle of the line, in its currency: the server's figures added up. */
export const settledTotal = (preview: Pick<FinanceBankReconcilePreview, 'items'>) => roundMoney(preview.items.reduce((sum, item) => sum + item.settled, 0))

/** The ticked items the line does not settle whole: what stays open of each, in its own currency. */
export const itemsLeftOpen = (preview: Pick<FinanceBankReconcilePreview, 'items'>) => preview.items.filter(item => !sameMoney(item.open_residual, 0))

/** An item in a currency other than the line's: it shows its own amount next to the one the sum uses. */
export const inOtherCurrency = (item: Pick<FinanceReconcileProposal, 'currency'>, currency: string) => item.currency !== currency

export type WriteOffMode = 'account' | 'rule'

/** What books the difference: an account (with an optional label) or a reconciliation rule that clears all of it. */
export interface WriteOff {
  mode: WriteOffMode
  accountId: number | null
  label: string
  ruleId: number | null
}

/**
 * The reconcile body: the ticked items, and, only while the server says something is left (`leftover`), what books it: the
 * account with its optional label, or the rule. Null when the contract would refuse it (nothing chosen, or a leftover without
 * an account or rule).
 */
export function buildReconcileBody(selected: readonly number[], leftover: boolean, writeOff: WriteOff): FinanceBankReconcile | null {
  const byRule = writeOff.mode === 'rule'
  if (leftover && !(byRule ? writeOff.ruleId : writeOff.accountId)) return null
  const label = writeOff.label.trim()
  const parsed = FinanceBankReconcileSchema.safeParse({
    ...(selected.length ? { move_line_ids: [...selected] } : {}),
    ...(leftover && byRule ? { reconcile_model_id: writeOff.ruleId } : {}),
    ...(leftover && !byRule ? { account_id: writeOff.accountId, ...(label ? { label } : {}) } : {}),
  })
  return parsed.success ? parsed.data : null
}
