import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { financeErrorKey, zatcaSubmissionFromDetails } from '../invoiceErrors'
import { INVOICE_KINDS, invoiceKindOf, invoiceRecordPath } from '../invoiceKinds'

const locale = (code: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../../../i18n/locales/${code}/finance-documents.json`), 'utf8')).financeDocuments

describe('API error codes', () => {
  it('every explained code has a message in both languages', () => {
    for (const code of ['not_draft', 'not_posted', 'has_payments', 'invalid_state', 'period_locked', 'schedule_stop_required', 'missing_exchange_rate', 'pdf_unavailable', 'zatca_not_onboarded', 'zatca_not_applicable', 'zatca_test_document', 'zatca_rejected', 'zatca_unavailable', 'zatca_local_error', 'zatca_unauthorized', 'retry_too_soon', 'amount_exceeds_residual', 'journal_currency_mismatch', 'module_disabled', 'postdated_cheques_disabled', 'cheque_account_not_reconcilable', 'cheques_unsettled', 'postdated_cheques_open', 'cheque_not_mature', 'cheque_bounced', 'cheque_in_deposit', 'cheque_already_cleared', 'cheque_number_missing', 'empty_deposit', 'invalid_deposit_accounts', 'deposit_has_bounced_cheques', 'deposit_already_cleared', 'purchase_nature_required', 'import_tax_mismatch', 'tax_setup_missing', 'fiscal_position_changed', 'invalid_tax_mapping', 'withholding_required', 'withholding_bill_first', 'withholding_registration_required', 'withholding_payment_reallocation', 'withholding_setup_missing', 'withholding_split_required', 'withholding_duplicate', 'withholding_mixed', 'withholding_tax_invalid', 'withholding_not_service']) {
      const key = financeErrorKey(code)
      expect(key, code).not.toBeNull()
      const name = key!.replace('financeDocuments.errors.', '')
      expect(locale('ar').errors[name], `ar ${code}`).toBeTruthy()
      expect(locale('en').errors[name], `en ${code}`).toBeTruthy()
    }
  })

  it('leaves unknown codes to the server message', () => {
    expect(financeErrorKey('invalid')).toBeNull()
  })

  it('reads the submission a failed ZATCA call carries', () => {
    const submission = { state: 'rejected', mode: 'clearance', errors: [{ code: 'BR-1', message: 'bad' }], warnings: [], qr_present: false, retry_count: 0, last_attempt_at: null, next_retry_at: null, environment: 'sandbox' }
    expect(zatcaSubmissionFromDetails({ submission })?.errors[0]?.code).toBe('BR-1')
    expect(zatcaSubmissionFromDetails({ submission: { state: 'weird' } })).toBeNull()
    expect(zatcaSubmissionFromDetails(undefined)).toBeNull()
  })
})

describe('document kinds', () => {
  it('each kind has its own list path and title wording in both languages', () => {
    expect(new Set(Object.values(INVOICE_KINDS).map(kind => kind.listPath)).size).toBe(4)
    for (const moveType of Object.keys(INVOICE_KINDS)) {
      for (const code of ['ar', 'en']) expect(Object.keys(locale(code).kinds[moveType]).sort()).toEqual(['empty', 'new', 'partner', 'partnerPlaceholder', 'record', 'title'])
    }
  })

  it('opens a record under the page of its own type', () => {
    expect(invoiceRecordPath('in_refund', 9)).toBe('/finance/purchases/refunds/9')
    expect(invoiceKindOf('out_receipt')).toBeNull()
  })

  it('gives each withholding settlement refusal its own explanation, so one code never stands for another remedy', () => {
    const codes = ['withholding_required', 'withholding_bill_first', 'withholding_registration_required', 'withholding_payment_reallocation', 'withholding_setup_missing', 'withholding_split_required']
    const keys = codes.map(code => financeErrorKey(code))
    expect(keys.every(Boolean)).toBe(true)
    expect(new Set(keys).size).toBe(codes.length)
  })
})
