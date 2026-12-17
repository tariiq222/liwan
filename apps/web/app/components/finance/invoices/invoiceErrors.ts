import { FinanceZatcaSubmissionSchema, type FinanceZatcaSubmission } from '@liwan/contracts'
import { financeApprovalErrorKey } from '../approvalErrors'

/** API error codes the Finance pages explain in the user's language; any other code shows the server's own message. */
const CODE_KEYS = {
  not_draft: 'notDraft',
  not_posted: 'notPosted',
  has_payments: 'hasPayments',
  invalid_state: 'invalidState',
  period_locked: 'periodLocked',
  missing_exchange_rate: 'missingExchangeRate',
  pdf_unavailable: 'pdfUnavailable',
  zatca_not_onboarded: 'zatcaNotOnboarded',
  zatca_not_applicable: 'zatcaNotApplicable',
  zatca_test_document: 'zatcaTestDocument',
  zatca_rejected: 'zatcaRejected',
  zatca_unavailable: 'zatcaUnavailable',
  zatca_local_error: 'zatcaLocalError',
  zatca_unauthorized: 'zatcaUnauthorized',
  retry_too_soon: 'retryTooSoon',
  amount_exceeds_residual: 'amountExceedsResidual',
  journal_currency_mismatch: 'journalCurrencyMismatch',
  no_journal: 'noJournal',
  purchase_nature_required: 'purchaseNatureRequired',
  import_tax_mismatch: 'importTaxMismatch',
  tax_setup_missing: 'taxSetupMissing',
  fiscal_position_changed: 'fiscalPositionChanged',
  invalid_tax_mapping: 'invalidTaxMapping',
  withholding_required: 'withholdingRequired',
  withholding_bill_first: 'withholdingBillFirst',
  withholding_registration_required: 'withholdingRegistrationRequired',
  withholding_payment_reallocation: 'withholdingPaymentReallocation',
  withholding_setup_missing: 'withholdingSetupMissing',
  withholding_split_required: 'withholdingSplitRequired',
  withholding_duplicate: 'withholdingDuplicate',
  withholding_mixed: 'withholdingMixed',
  withholding_tax_invalid: 'withholdingTaxInvalid',
  withholding_not_service: 'withholdingNotService',
} as const

export function financeErrorKey(code: string): string | null {
  const key = (CODE_KEYS as Record<string, string>)[code]
  if (key) return `financeDocuments.errors.${key}`
  return financeApprovalErrorKey(code)
}

/** The submission a failed ZATCA call carries in `details.submission`, with ZATCA's own codes and messages. */
export function zatcaSubmissionFromDetails(details: Record<string, unknown> | undefined): FinanceZatcaSubmission | null {
  const parsed = FinanceZatcaSubmissionSchema.safeParse(details?.submission)
  return parsed.success ? parsed.data : null
}
