import { FinanceBankReconcileSchema, type FinanceAccount, type FinanceBankReconcile, type FinanceReconcileProposal } from '@liwan/contracts'
import { roundMoney, sameMoney } from './bankModel'

/** The leftover of a reconciliation is never booked on these (the server refuses them): receivable, payable and liquidity. */
const NON_WRITE_OFF_TYPES: readonly FinanceAccount['account_type'][] = ['asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card']

export const canWriteOffTo = (account: Pick<FinanceAccount, 'account_type'>) => !NON_WRITE_OFF_TYPES.includes(account.account_type)

/** The ticked ids after one item is ticked (`on`) or cleared, in the order they were ticked. */
export function toggleSelected(selected: readonly number[], id: number, on: boolean): number[] {
  const rest = selected.filter(value => value !== id)
  return on ? [...rest, id] : rest
}

/** What the ticked open items clear of the line. */
export function selectedTotal(proposals: readonly Pick<FinanceReconcileProposal, 'id' | 'amount_residual'>[], selected: readonly number[]): number {
  return roundMoney(proposals.filter(proposal => selected.includes(proposal.id)).reduce((sum, proposal) => sum + proposal.amount_residual, 0))
}

/** What stays uncleared: the line's residual less the ticked items. */
export const remainingDifference = (lineResidual: number, selected: number) => roundMoney(lineResidual - selected)

export type WriteOffMode = 'account' | 'rule'

/** What books the difference: an account (with an optional label) or a reconciliation rule that clears all of it. */
export interface WriteOff {
  mode: WriteOffMode
  accountId: number | null
  label: string
  ruleId: number | null
}

/**
 * The reconcile body: the ticked items, and, only while a difference remains, what books it: the account with its optional
 * label, or the rule. Null when the contract would refuse it (nothing chosen, or a difference without an account or rule).
 */
export function buildReconcileBody(selected: readonly number[], difference: number, writeOff: WriteOff): FinanceBankReconcile | null {
  const writing = !sameMoney(difference, 0)
  const byRule = writeOff.mode === 'rule'
  if (writing && !(byRule ? writeOff.ruleId : writeOff.accountId)) return null
  const label = writeOff.label.trim()
  const parsed = FinanceBankReconcileSchema.safeParse({
    ...(selected.length ? { move_line_ids: [...selected] } : {}),
    ...(writing && byRule ? { reconcile_model_id: writeOff.ruleId } : {}),
    ...(writing && !byRule ? { account_id: writeOff.accountId, ...(label ? { label } : {}) } : {}),
  })
  return parsed.success ? parsed.data : null
}
