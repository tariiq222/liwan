import type { Agreement, AgreementFlow, AgreementLimit } from '@liwan/commercial-contracts'
import { ltr } from './aiProvider'
import { formatAgreedStorage, STORAGE_LIMIT_KEY } from './storage'
import { LIMIT_FIELD } from './vendorAgreements'
import { keyLabel } from './vendorCommercial'

// Words for the flow the control plane answers with: whose turn a deal is, since when and what comes next. Nothing here works out a stage, a turn or a next action.
type Translate = (key: string, named?: Record<string, unknown>) => string

/** A step a person takes, by `next` and the reason beside it; each one is said after whose turn it is. */
const STEPS: Record<string, string> = {
  'issue': 'issue', 'issue:approved': 'issue', 'revise:returned': 'revise',
  'approve:below_floor': 'approve', 'approve:no_guide_price': 'approve', 'approve:ai_above_default': 'approve',
  'pay': 'pay', 'pay:trial': 'payTrial', 'pay:transfer_rejected': 'payAgain', 'review_transfer:transfer_under_review': 'reviewTransfer',
  'repair_delivery:delivery_stalled': 'repairDelivery', 'repair_delivery:setup_delayed': 'repairSetup', 'repair_delivery:setup_overdue': 'repairSetupOverdue', 'repair_delivery:refunded': 'repairRefunded', 'withdraw:refunded': 'withdrawRefunded', 'withdraw:deferred': 'withdrawRefused',
  'fit_usage:above_usage': 'fitUsage', 'fit_usage:deferred': 'fitUsage',
}
/** What happens by itself, as a sentence of its own. */
const BY_ITSELF: Record<string, string> = {
  'deliver': 'deliver', 'first_invoice:trial': 'trial', 'start_at_renewal': 'startsAtRenewal', 'start_at_renewal:usage_unknown': 'usageUnknown', 'start_at_renewal:deferred': 'triedAgain', 'none': 'renews', 'none:trial': 'trialFree', 'none:ending': 'ending',
}
const DATED = new Set(['repairSetup', 'pay', 'payAgain', 'payTrial', 'fitUsage', 'trial', 'startsAtRenewal', 'usageUnknown', 'triedAgain', 'renews', 'trialFree', 'ending'])

/** The sentence of a flow: a person's step or something that comes by itself. Null when there is nothing to add to the stage, or the reason is one this console does not know. */
export function flowSentence(flow: AgreementFlow): { key: string; step: boolean } | null {
  const named = flow.reason ? `${flow.next}:${flow.reason}` : flow.next
  const key = STEPS[named] ?? BY_ITSELF[named]
  // No refund comes by itself: the setup may have written, still runs, or finance has not confirmed the payment.
  if (key === 'repairSetup' && !flow.on) return { key: 'repairSetupHeld', step: true }
  return !key || (DATED.has(key) && !flow.on) ? null : { key, step: named in STEPS }
}

/** Whether the turn is the reader's: the seller's is the one who wrote the deal, the owner's and finance's anyone who holds their grant. */
export function isOwnTurn(agreement: Pick<Agreement, 'flow' | 'seller'>, reader: { id: number | null; canApprove: boolean; canBill: boolean }): boolean {
  if (agreement.flow.turn === 'seller') return agreement.seller !== null && agreement.seller.id === reader.id
  return agreement.flow.turn === 'owner' ? reader.canApprove : agreement.flow.turn === 'finance' && reader.canBill
}

/** A limit that is exceeded, in words: what it counts, how much is used and how much was agreed. */
export function limitWords(limit: Pick<AgreementLimit, 'key' | 'used' | 'agreed'>, t: Translate, te: (key: string) => boolean): { limit: string; used: string; agreed: string } {
  const amount = (value: number) => (limit.key === STORAGE_LIMIT_KEY ? ltr(formatAgreedStorage(value)) : String(value))
  const field = LIMIT_FIELD[limit.key]
  return { limit: field ? t(`vendor.processLog.fields.${field}`) : keyLabel(limit.key, t, te), used: amount(limit.used), agreed: amount(limit.agreed) }
}
