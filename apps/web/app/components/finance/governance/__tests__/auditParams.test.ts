import { describe, expect, it } from 'vitest'
import ar from '../../../../../i18n/locales/ar/finance-governance.json'
import en from '../../../../../i18n/locales/en/finance-governance.json'
import { FinanceAuditActionSchema } from '@liwan/contracts'
import { AUDIT_ACTIONS, AUDIT_PAGE_SIZE, auditActiveFilterCount, auditFiltersFromQuery, auditListParams, auditOutcome, auditRecordKey, formatAuditTime } from '../auditParams'

describe('audit list filters', () => {
  it('reads the action, the days and the page out of the query', () => {
    expect(auditFiltersFromQuery({ action: 'zatca_onboarded', date_from: '2026-10-01', date_to: '2026-10-20', page: '3' }))
      .toEqual({ action: 'zatca_onboarded', dateFrom: '2026-10-01', dateTo: '2026-10-20', page: 3 })
  })

  it('drops what the API would refuse', () => {
    expect(auditFiltersFromQuery({ action: 'delete_everything', date_from: 'yesterday', page: '0' }))
      .toEqual({ action: null, dateFrom: null, dateTo: null, page: 1 })
    expect(auditFiltersFromQuery({ date_from: '2026-10-20', date_to: '2026-10-01' }).dateTo).toBeNull()
  })

  it('offers every action of the contract, including the ones added for payments, assets, budgets, partners, cheques, reconciliation rules and approvals', () => {
    expect(AUDIT_ACTIONS).toEqual(FinanceAuditActionSchema.options)
    expect(AUDIT_ACTIONS).toEqual(expect.arrayContaining([
      'payment_cancelled', 'asset_validated', 'budget_confirmed', 'partner_created', 'analytic_account_changed', 'bank_line_reconciled',
      'bank_proposal_confirmed', 'reconcile_model_created', 'cheque_bounced', 'cheque_deposit_validated', 'finance_settings_changed', 'approval_submitted', 'approval_consumed',
    ]))
  })

  it('names every action of the contract in both locales', () => {
    for (const labels of [ar.financeGovernance.audit.actions, en.financeGovernance.audit.actions]) {
      expect(Object.keys(labels).sort()).toEqual([...AUDIT_ACTIONS].sort())
    }
  })

  it('counts the applied filters', () => {
    expect(auditActiveFilterCount(auditFiltersFromQuery({}))).toBe(0)
    expect(auditActiveFilterCount(auditFiltersFromQuery({ action: 'company_written', date_from: '2026-10-01' }))).toBe(2)
  })

  it('asks the server for one page at the right offset', () => {
    expect(auditListParams(auditFiltersFromQuery({ page: '2', action: 'company_written' })))
      .toEqual({ action: 'company_written', limit: AUDIT_PAGE_SIZE, offset: AUDIT_PAGE_SIZE })
    expect(auditListParams(auditFiltersFromQuery({}))).toEqual({ limit: AUDIT_PAGE_SIZE, offset: 0 })
  })
})

describe('audit time', () => {
  it('formats the moment with Latin digits in the locale of the user', () => {
    expect(formatAuditTime('2026-10-19T09:30:00Z', 'en')).toMatch(/2026/)
    expect(formatAuditTime('2026-10-19T09:30:00Z', 'ar')).toMatch(/2026/)
  })
})

describe('audit record and outcome text', () => {
  it('names the kind of record, telling an invoice from a journal entry and falling back for unmapped models', () => {
    expect(auditRecordKey({ action: 'invoice_posted', res_model: 'account.move' })).toBe('invoice')
    expect(auditRecordKey({ action: 'entry_posted', res_model: 'account.move' })).toBe('entry')
    expect(auditRecordKey({ action: 'approval_submitted', res_model: 'account.move' })).toBe('move')
    expect(auditRecordKey({ action: 'approval_submitted', res_model: 'account.payment' })).toBe('account_payment')
    expect(auditRecordKey({ action: 'cheque_deposit_validated', res_model: 'account.check.deposit' })).toBe('account_check_deposit')
    expect(auditRecordKey({ action: 'reconcile_model_created', res_model: 'account.reconcile.model' })).toBe('account_reconcile_model')
    expect(auditRecordKey({ action: 'finance_settings_changed', res_model: 'liwan.finance.settings' })).toBe('liwan_finance_settings')
    expect(auditRecordKey({ action: 'zakat_reviewed', res_model: 'liwan.finance.zakat.review' })).toBe('liwan_finance_zakat_review')
    expect(auditRecordKey({ action: 'fiscal_position_changed', res_model: 'account.fiscal.position' })).toBe('account_fiscal_position')
    expect(auditRecordKey({ action: 'zakat_reviewed', res_model: 'something.else' })).toBe('other')
  })

  it('turns the stored outcome into a locale key with its figures only for the actions that write it', () => {
    expect(auditOutcome('CSV file, 12 lines', 'bank_statement_imported')).toEqual({ key: 'importedFile', params: { format: 'CSV', lines: '12' } })
    expect(auditOutcome('OFX file, 3 lines', 'bank_statement_imported')).toEqual({ key: 'importedFile', params: { format: 'OFX', lines: '3' } })
    expect(auditOutcome('CAMT file, 3 lines', 'bank_statement_imported')).toEqual({ key: 'importedFile', params: { format: 'CAMT', lines: '3' } })
    expect(auditOutcome('CSV file, 12 lines, 2 locked lines skipped', 'bank_statement_imported'))
      .toEqual({ key: 'importedFileSkipped', params: { format: 'CSV', lines: '12', skipped: '2' } })
    expect(auditOutcome('4 lines, 2 proposed', 'bank_statement_auto_reconciled')).toEqual({ key: 'linesProposed', params: { lines: '4', proposed: '2' } })
    expect(auditOutcome('3 lines', 'bank_statement_created')).toEqual({ key: 'lines', params: { lines: '3' } })
    expect(auditOutcome('5 lines', 'bank_proposals_batch_confirmed')).toEqual({ key: 'lines', params: { lines: '5' } })
    expect(auditOutcome('2 lines', 'budget_lines_distributed')).toEqual({ key: 'lines', params: { lines: '2' } })
    expect(auditOutcome('3 entries', 'asset_depreciation_computed')).toEqual({ key: 'entries', params: { count: '3' } })
    expect(auditOutcome('statement 42', 'bank_statement_deleted')).toEqual({ key: 'statement', params: { id: '42' } })
    expect(auditOutcome('sold for 1500.0', 'asset_disposed')).toEqual({ key: 'soldFor', params: { amount: '1500.0' } })
    expect(auditOutcome('base 2416.0', 'zakat_reviewed')).toEqual({ key: 'zakatBase', params: { amount: '2416.0' } })
    expect(auditOutcome('add 10.5', 'zakat_adjustment_added')).toEqual({ key: 'zakatAdjustment', params: { kind: 'add', amount: '10.5' } })
    expect(auditOutcome('deduct 25.0', 'zakat_adjustment_removed')).toEqual({ key: 'zakatAdjustment', params: { kind: 'deduct', amount: '25.0' } })
    expect(auditOutcome('2026:closed', 'fiscal_year_closed')).toEqual({ key: 'yearClosed', params: { year: '2026', state: 'closed' } })
    expect(auditOutcome('2026-06-30>2025-01-01', 'lock_date_changed')).toEqual({ key: 'lockChange', params: { old: '2026-06-30', new: '2025-01-01' } })
    expect(auditOutcome('>2026-06-30', 'lock_date_changed')).toEqual({ key: 'lockChange', params: { old: '', new: '2026-06-30' } })
    expect(auditOutcome('2026-09-30>', 'hard_lock_set')).toEqual({ key: 'lockChange', params: { old: '2026-09-30', new: '' } })
    expect(auditOutcome('2026-06-30>2026-07-01', 'recurring_redated')).toEqual({ key: 'lockChange', params: { old: '2026-06-30', new: '2026-07-01' } })
    expect(auditOutcome('4', 'zatca_test_documents_acknowledged')).toEqual({ key: 'testDocuments', params: { count: '4' } })
    expect(auditOutcome('4', 'approval_consumed')).toEqual({ key: 'approvalRequest', params: { id: '4' } })
    for (const action of ['approval_submitted', 'approval_approved', 'approval_rejected', 'approval_released'] as const) {
      expect(auditOutcome('12:3', action)).toEqual({ key: 'approvalRequest', params: { id: '12' } })
    }
    expect(auditOutcome('2026:3', 'approval_submitted')).toEqual({ key: 'approvalRequest', params: { id: '2026' } })
    expect(auditOutcome('add 10.5', 'fx_revaluation_cancelled')).toBeNull()
    expect(auditOutcome('5 lines', 'fx_revaluation_cancelled')).toBeNull()
    expect(auditOutcome('4', 'invoice_posted')).toBeNull()
    expect(auditOutcome('12 lines, 3 reconciled', 'bank_statement_imported')).toBeNull()
    expect(auditOutcome('vendor_withholding: off>suggest', 'finance_settings_changed')).toBeNull()
    expect(auditOutcome('auto_match_scope: certain_only>rules_with_review; 2 reconcile rules set to manual', 'finance_settings_changed')).toBeNull()
    expect(auditOutcome('posted', 'invoice_posted')).toBeNull()
  })

  it('has a label for every kind of record and every outcome shape in both locales', () => {
    const shapeKeys = [
      'importedFile', 'importedFileSkipped', 'linesProposed', 'lines', 'entries', 'statement', 'soldFor', 'zakatBase',
      'zakatAdjustment', 'yearClosed', 'lockChange', 'lockNone', 'testDocuments', 'approvalRequest',
    ].sort()
    for (const audit of [ar.financeGovernance.audit, en.financeGovernance.audit]) {
      const keys = [
        'invoice', 'entry', 'move', 'other', 'res_partner', 'account_fiscal_position', 'mis_budget_by_account', 'account_bank_statement',
        'account_check_deposit', 'account_reconcile_model', 'liwan_finance_settings',
      ]
      for (const key of keys) expect(audit.records).toHaveProperty(key)
      expect(Object.keys(audit.outcomeShapes).sort()).toEqual(shapeKeys)
    }
  })
})
