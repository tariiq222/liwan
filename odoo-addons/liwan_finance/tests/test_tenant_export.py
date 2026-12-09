# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'finance_journals',
    'finance_accounts',
    'finance_taxes',
    'finance_moves',
    'finance_move_lines',
    'finance_payments',
    'finance_partners',
    'finance_zakat_adjustments',
    'finance_zakat_reviews',
)
ZATCA_SECRET_FIELDS = (
    'l10n_sa_csr',
    'l10n_sa_csr_errors',
    'l10n_sa_compliance_csid_json',
    'l10n_sa_production_csid_json',
    'l10n_sa_compliance_csid_certificate_id',
    'l10n_sa_production_csid_certificate_id',
    'l10n_sa_latest_submission_hash',
    'restrict_mode_hash_table',
)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceTenantExport(TransactionCase):

    def test_finance_datasets_are_exported_across_companies(self):
        company = self.env.company
        journal = self.env['account.journal'].search([('company_id', '=', company.id)], limit=1)
        account = self.env['account.account'].search([('company_ids', 'in', company.id)], limit=1)
        partner = self.env['res.partner'].create({'name': 'Export Finance Vendor', 'supplier_rank': 1})
        adjustment = self.env['liwan.finance.zakat.adjustment'].create({
            'company_id': company.id,
            'date_to': '2026-12-31',
            'kind': 'add',
            'label': 'Export Zakat Adjustment',
            'amount': 100.0,
        })
        datasets = assert_contribution(self, KEYS, required={
            'finance_journals': ('id', 'name', 'code', 'type', 'company_id'),
            'finance_accounts': ('id', 'code', 'name', 'account_type'),
            'finance_taxes': ('id', 'name', 'amount', 'type_tax_use', 'company_id'),
            'finance_moves': ('id', 'name', 'move_type', 'state', 'journal_id', 'company_id', 'amount_total'),
            'finance_move_lines': ('id', 'move_id', 'account_id', 'debit', 'credit', 'balance'),
            'finance_payments': ('id', 'name', 'amount', 'payment_type', 'company_id'),
            'finance_partners': ('id', 'name', 'vat', 'customer_rank', 'supplier_rank'),
            'finance_zakat_adjustments': ('id', 'company_id', 'date_to', 'kind', 'label', 'amount'),
            'finance_zakat_reviews': ('id', 'company_id', 'date_to', 'base', 'zakat_due', 'fingerprint'),
        })
        if journal:
            self.assertIn(journal.id, column(datasets['finance_journals'], rows_of(datasets['finance_journals']), 'id'))
        if account:
            account_rows = rows_of(datasets['finance_accounts'])
            self.assertIn(account.id, column(datasets['finance_accounts'], account_rows, 'id'))
        self.assertIn(partner.id, column(datasets['finance_partners'], rows_of(datasets['finance_partners']), 'id'))
        self.assertIn(
            adjustment.id,
            column(datasets['finance_zakat_adjustments'], rows_of(datasets['finance_zakat_adjustments']), 'id'),
        )
        self.assertTrue(datasets['finance_moves']['files'])
        self.assertTrue(datasets['finance_partners']['filter']['scope'])

    def test_zatca_csids_keys_and_tokens_are_never_exported(self):
        datasets = assert_contribution(self, KEYS)
        journal_header = set(datasets['finance_journals']['header'])
        for field_name in ZATCA_SECRET_FIELDS:
            self.assertNotIn(field_name, journal_header)
        move_header = set(datasets['finance_moves']['header'])
        for forbidden in ('access_token', 'inalterable_hash', 'l10n_sa_invoice_signature', 'sending_data'):
            self.assertNotIn(forbidden, move_header)
        self.assertNotIn('credential', datasets['finance_zakat_reviews']['header'])
        exported_models = {model for key in KEYS for model in datasets[key]['models']}
        self.assertNotIn('certificate.key', exported_models)
        self.assertNotIn('certificate.certificate', exported_models)
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['certificate.key'], 'credentials')
        self.assertEqual(technical['certificate.certificate'], 'credentials')
        self.assertEqual(technical['liwan.finance.audit.event'], 'log')
        self.assertEqual(technical['liwan.finance.idempotency'], 'runtime_state')
