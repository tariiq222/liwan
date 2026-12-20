import { agreementFlowSchema, customerAgreementFlowSchema, type AgreementFlow, type CustomerAgreementFlow } from './commercial/agreement-flow.js'

/** Flows a screen test can render, one for each case the server answers with, parsed by the contract. Only tests import this file. */

const since = '2031-01-01T10:00:00.000Z', on = '2031-02-01', due = '2031-01-08'
const amount = { currency: 'SAR', exponent: 2, minor: 70000 }
/** The order and invoice of an amount, unless the test names others: the two go together with it. */
const asked = (over: Partial<AgreementFlow | CustomerAgreementFlow>) => over.amount ? { order_id: 'order-pay-1', invoice_id: 'inv-1' } : { order_id: null, invoice_id: null }
const limit = { key: 'users.limit', used: 12, agreed: 5, observed_at: '2031-01-24T10:00:00.000Z' }

export const agreementFlow = (over: Partial<AgreementFlow> = {}): AgreementFlow =>
  agreementFlowSchema.parse({ stage: 'draft', turn: 'seller', since, next: 'issue', reason: null, on: null, amount: null, ...asked(over), limit: null, returned: null, ...over })
export const customerAgreementFlow = (over: Partial<CustomerAgreementFlow> = {}): CustomerAgreementFlow =>
  customerAgreementFlowSchema.parse({ turn: 'none', since, next: 'none', reason: null, on: null, amount: null, ...asked(over), limit: null, ...over })

export const AGREEMENT_FLOWS = {
  draft: agreementFlow(),
  draft_returned: agreementFlow({ next: 'revise', reason: 'returned', returned: { by: { id: 1, display_name: 'Owner' }, at: since, reason: 'Raise the amount to the floor' } }),
  draft_approved: agreementFlow({ reason: 'approved' }),
  awaiting_approval: agreementFlow({ stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: 'below_floor' }),
  draft_ending: agreementFlow({ turn: 'none', next: 'none', reason: 'ending', on }),
  awaiting_payment: agreementFlow({ stage: 'issued', turn: 'customer', next: 'pay', on: due, amount }),
  transfer_under_review: agreementFlow({ stage: 'issued', turn: 'finance', next: 'review_transfer', reason: 'transfer_under_review', amount }),
  transfer_rejected: agreementFlow({ stage: 'issued', turn: 'customer', next: 'pay', reason: 'transfer_rejected', on: due, amount }),
  refunded: agreementFlow({ stage: 'issued', turn: 'seller', next: 'withdraw', reason: 'refunded', amount }),
  delivering: agreementFlow({ stage: 'issued', turn: 'system', next: 'deliver', amount }),
  delivery_stalled: agreementFlow({ stage: 'issued', turn: 'seller', next: 'repair_delivery', reason: 'delivery_stalled', amount }),
  setup_delayed: agreementFlow({ stage: 'issued', turn: 'seller', next: 'repair_delivery', reason: 'setup_delayed', on: due, amount }),
  setup_held: agreementFlow({ stage: 'issued', turn: 'seller', next: 'repair_delivery', reason: 'setup_delayed', amount }),
  setup_overdue: agreementFlow({ stage: 'issued', turn: 'seller', next: 'repair_delivery', reason: 'setup_overdue', amount }),
  trial: agreementFlow({ stage: 'active', turn: 'system', next: 'first_invoice', reason: 'trial', on }),
  trial_first_invoice: agreementFlow({ stage: 'active', turn: 'customer', next: 'pay', reason: 'trial', on, amount }),
  active: agreementFlow({ stage: 'active', turn: 'system', next: 'none', on }),
  active_unpaid: agreementFlow({ stage: 'active', turn: 'customer', next: 'pay', on: due, amount }),
  active_under_review: agreementFlow({ stage: 'active', turn: 'finance', next: 'review_transfer', reason: 'transfer_under_review', amount }),
  active_ending: agreementFlow({ stage: 'active', turn: 'none', next: 'none', reason: 'ending', on }),
  scheduled: agreementFlow({ stage: 'scheduled', turn: 'system', next: 'start_at_renewal', on }),
  scheduled_usage_unknown: agreementFlow({ stage: 'scheduled', turn: 'system', next: 'start_at_renewal', reason: 'usage_unknown', on }),
  scheduled_above_usage: agreementFlow({ stage: 'scheduled', turn: 'customer', next: 'fit_usage', reason: 'above_usage', on, limit }),
  scheduled_deferred: agreementFlow({ stage: 'scheduled', turn: 'customer', next: 'fit_usage', reason: 'deferred', on, limit }),
  scheduled_refused: agreementFlow({ stage: 'scheduled', turn: 'seller', next: 'withdraw', reason: 'deferred', on }),
  scheduled_ending: agreementFlow({ stage: 'scheduled', turn: 'none', next: 'none', reason: 'ending', on }),
  closed: agreementFlow({ stage: 'withdrawn', turn: 'none', next: 'none' }),
} as const satisfies Record<string, AgreementFlow>

export const CUSTOMER_AGREEMENT_FLOWS = {
  active: customerAgreementFlow({ on }),
  pay: customerAgreementFlow({ turn: 'customer', next: 'pay', on: due, amount }),
  under_review: customerAgreementFlow({ turn: 'vendor', next: 'wait', reason: 'under_review', amount }),
  preparing: customerAgreementFlow({ turn: 'vendor', next: 'wait', amount }),
  refunded: customerAgreementFlow({ turn: 'vendor', next: 'wait', reason: 'refunded', amount }),
  setup_delayed: customerAgreementFlow({ turn: 'vendor', next: 'wait', reason: 'setup_delayed', amount }),
  setup_refund_day: customerAgreementFlow({ turn: 'vendor', next: 'wait', reason: 'setup_delayed', on: due, amount }),
  setup_overdue: customerAgreementFlow({ turn: 'vendor', next: 'wait', reason: 'setup_overdue', amount }),
  ending: customerAgreementFlow({ reason: 'ending', on }),
  scheduled: customerAgreementFlow({ next: 'wait', on }),
  above_usage: customerAgreementFlow({ turn: 'customer', next: 'fit_usage', reason: 'above_usage', on, limit }),
  deferred: customerAgreementFlow({ turn: 'customer', next: 'fit_usage', reason: 'deferred', on, limit }),
} as const satisfies Record<string, CustomerAgreementFlow>
