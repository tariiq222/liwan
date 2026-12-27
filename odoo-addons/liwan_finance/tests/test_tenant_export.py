# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import TransactionCase, tagged

from .zatca_common import LiwanZatcaCase
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    datasets_by_key,
    rows_of,
)

KEYS = (
    'finance_journals',
    'finance_accounts',
    'finance_taxes',
    'finance_fiscal_positions',
    'finance_moves',
    'finance_move_lines',
    'finance_payments',
    'finance_check_deposits',
    'finance_entry_templates',
    'finance_entry_template_lines',
    'finance_payment_withholding',
    'finance_partners',
    'finance_settings',
    'finance_payment_reminder_steps',
    'finance_payment_reminders',
    'finance_paid_announcements',
    'finance_paid_announcement_lines',
    'finance_currency_rates',
    'finance_fx_revaluations',
    'finance_fx_revaluation_lines',
    'finance_reconcile_models',
    'finance_reconcile_model_lines',
    'finance_bank_proposals',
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

    def _create_balanced_entry(self, company, journal, debit_account, credit_account, ref):
        move = self.env['account.move'].with_company(company).create({
            'move_type': 'entry',
            'company_id': company.id,
            'journal_id': journal.id,
            'ref': ref,
            'line_ids': [
                Command.create({'account_id': debit_account.id, 'name': f'{ref} debit', 'debit': 125.0, 'credit': 0.0}),
                Command.create({'account_id': credit_account.id, 'name': f'{ref} credit', 'debit': 0.0, 'credit': 125.0}),
            ],
        })
        move.action_post()
        return move

    def test_finance_datasets_are_exported_across_companies_with_rows_and_attachments(self):
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Export Finance Branch', 'parent_id': company.id})

        root_journal = self.env['account.journal'].search(
            [('company_id', '=', company.id), ('type', '=', 'general')], limit=1,
        )
        branch_journal = self.env['account.journal'].search(
            [('company_id', '=', branch.id), ('type', '=', 'general')], limit=1,
        )
        bank_journal = self.env['account.journal'].search(
            [('company_id', '=', company.id), ('type', 'in', ('bank', 'cash'))], limit=1,
        )
        accounts = self.env['account.account'].search(
            [('company_ids', 'in', company.id), ('account_type', 'not in', ('asset_receivable', 'liability_payable'))],
            limit=2,
        )
        self.assertTrue(root_journal and branch_journal and bank_journal and len(accounts) == 2)

        partner = self.env['res.partner'].create({'name': 'Export Finance Vendor', 'supplier_rank': 1})
        position = self.env['account.fiscal.position'].with_company(company).create({
            'name': 'Export Fiscal Position', 'company_id': company.id, 'auto_apply': False,
        })
        partner.with_company(company).write({'property_account_position_id': position.id})
        expense_account = self.env['account.account'].search([
            ('company_ids', 'in', company.id), ('account_type', '=', 'expense'),
        ], limit=1)
        bill = self.env['account.move'].with_company(company).create({
            'move_type': 'in_invoice', 'partner_id': partner.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Export service', 'quantity': 1, 'price_unit': 100.0, 'account_id': expense_account.id,
                'tax_ids': [Command.clear()], 'liwan_purchase_nature': 'service',
            })],
        })
        root_move = self._create_balanced_entry(company, root_journal, accounts[0], accounts[1], 'Export Root Entry')
        branch_move = self._create_balanced_entry(branch, branch_journal, accounts[0], accounts[1], 'Export Branch Entry')
        attachment = self.env['ir.attachment'].create({
            'name': 'export_entry_voucher.txt',
            'raw': b'finance export voucher',
            'res_model': 'account.move',
            'res_id': root_move.id,
            'type': 'binary',
        })
        payment = self.env['account.payment'].with_company(company).create({
            'company_id': company.id,
            'journal_id': bank_journal.id,
            'payment_type': 'outbound',
            'partner_type': 'supplier',
            'partner_id': partner.id,
            'amount': 50.0,
            'memo': 'Export Finance Payment',
        })
        adjustment = self.env['liwan.finance.zakat.adjustment'].create({
            'company_id': branch.id,
            'date_to': '2026-12-31',
            'kind': 'add',
            'label': 'Export Zakat Adjustment',
            'amount': 100.0,
        })
        template = self.env['account.move.template'].with_company(company).create({
            'name': 'Export Rent Template',
            'company_id': company.id,
            'journal_id': root_journal.id,
            'ref': 'EXP-RENT',
            'line_ids': [
                Command.create({'sequence': 1, 'name': 'Rent', 'account_id': accounts[0].id, 'type': 'input', 'move_line_type': 'dr'}),
                Command.create({'sequence': 2, 'name': 'Payable', 'account_id': accounts[1].id, 'type': 'computed',
                                'move_line_type': 'cr', 'python_code': 'L1'}),
            ],
        })

        datasets = assert_contribution(self, KEYS, required={
            'finance_journals': ('id', 'name', 'code', 'type', 'company_id', 'check_manual_sequencing'),
            'finance_accounts': ('id', 'code', 'name', 'account_type'),
            'finance_taxes': ('id', 'name', 'amount', 'type_tax_use', 'company_id'),
            'finance_fiscal_positions': ('id', 'name', 'company_id', 'auto_apply', 'active'),
            'finance_moves': (
                'id', 'name', 'move_type', 'state', 'journal_id', 'company_id', 'amount_total',
                'auto_post', 'auto_post_until', 'auto_post_origin_id',
                'liwan_recurring_author_id', 'liwan_recurring_anchor_date', 'liwan_hold_reason',
            ),
            'finance_move_lines': ('id', 'move_id', 'account_id', 'debit', 'credit', 'balance', 'check_deposit_id'),
            'finance_payments': ('id', 'name', 'amount', 'payment_type', 'company_id', 'liwan_is_cheque', 'liwan_cheque_maturity_date'),
            'finance_check_deposits': ('id', 'company_id', 'deposit_date', 'check_payment_ids'),
            'finance_entry_templates': ('id', 'name', 'company_id', 'journal_id', 'ref', 'active'),
            'finance_entry_template_lines': (
                'id', 'template_id', 'sequence', 'name', 'account_id', 'type', 'python_code', 'move_line_type', 'company_id',
            ),
            'finance_partners': ('id', 'name', 'vat', 'customer_rank', 'supplier_rank'),
            'finance_settings': (
                'id', 'company_id', 'revision', 'module_assets', 'module_multi_currency',
                'module_recurring', 'recurring_on_lock', 'cheques_postdated', 'fx_reversal', 'fx_revaluation_method',
                'auto_match_scope', 'payment_reminders_enabled',
            ),
            'finance_payment_reminder_steps': ('id', 'company_id', 'settings_id', 'offset_days'),
            'finance_paid_announcements': ('id', 'company_id', 'move_id', 'announced_at', 'commercial_partner_id', 'customer_external_ref'),
            'finance_paid_announcement_lines': ('id', 'company_id', 'announcement_id', 'position', 'product_code', 'quantity'),
            'finance_payment_reminders': ('id', 'company_id', 'move_id', 'offset_days', 'due_date', 'mail_id', 'create_date'),
            'finance_currency_rates': ('id', 'currency_id', 'company_id', 'rate'),
            'finance_fx_revaluations': ('id', 'date', 'method', 'reversal', 'company_id'),
            'finance_fx_revaluation_lines': ('id', 'run_id', 'currency_id', 'company_id', 'adjustment'),
            'finance_reconcile_models': ('id', 'company_id', 'name', 'active', 'trigger', 'match_label', 'match_amount'),
            'finance_reconcile_model_lines': ('id', 'model_id', 'account_id', 'amount_type', 'amount_string'),
            'finance_bank_proposals': ('id', 'company_id', 'statement_line_id', 'reconcile_model_id', 'state'),
            'finance_zakat_adjustments': ('id', 'company_id', 'date_to', 'kind', 'label', 'amount'),
            'finance_zakat_reviews': ('id', 'company_id', 'date_to', 'base', 'zakat_due', 'fingerprint'),
        })

        journal_ids = set(column(datasets['finance_journals'], rows_of(datasets['finance_journals']), 'id'))
        self.assertIn(root_journal.id, journal_ids)
        self.assertIn(branch_journal.id, journal_ids)

        account_ids = set(column(datasets['finance_accounts'], rows_of(datasets['finance_accounts']), 'id'))
        self.assertTrue({accounts[0].id, accounts[1].id} <= account_ids)

        move_ids = set(column(datasets['finance_moves'], rows_of(datasets['finance_moves']), 'id'))
        self.assertIn(root_move.id, move_ids)
        self.assertIn(branch_move.id, move_ids)

        move_line_ids = set(column(datasets['finance_move_lines'], rows_of(datasets['finance_move_lines']), 'id'))
        for line in root_move.line_ids | branch_move.line_ids:
            self.assertIn(line.id, move_line_ids)

        self.assertIn(payment.id, column(datasets['finance_payments'], rows_of(datasets['finance_payments']), 'id'))
        self.assertIn(template.id, column(datasets['finance_entry_templates'], rows_of(datasets['finance_entry_templates']), 'id'))
        template_line_ids = set(column(datasets['finance_entry_template_lines'], rows_of(datasets['finance_entry_template_lines']), 'id'))
        self.assertTrue(set(template.line_ids.ids) <= template_line_ids)
        self.assertIn(partner.id, column(datasets['finance_partners'], rows_of(datasets['finance_partners']), 'id'))
        self.assertIn(
            adjustment.id,
            column(datasets['finance_zakat_adjustments'], rows_of(datasets['finance_zakat_adjustments']), 'id'),
        )
        self.assertTrue(datasets['finance_partners']['filter']['scope'])
        steps = self.env['liwan.finance.settings'].search([('company_id', '=', branch.id)]).payment_reminder_step_ids
        step_ids = set(column(datasets['finance_payment_reminder_steps'], rows_of(datasets['finance_payment_reminder_steps']), 'id'))
        self.assertTrue(steps and set(steps.ids) <= step_ids)

        # T1 fields travel with their datasets: position, mapping relations, party override and line nature.
        position_header = datasets['finance_fiscal_positions']['header']
        position_rows = rows_of(datasets['finance_fiscal_positions'])
        position_ids = column(datasets['finance_fiscal_positions'], position_rows, 'id')
        self.assertIn(position.id, position_ids)
        position_row = position_rows[position_ids.index(position.id)]
        self.assertEqual(position_row[position_header.index('name')], 'Export Fiscal Position')
        self.assertEqual(position_row[position_header.index('company_id')], company.id)
        self.assertIn('tax_ids', position_header)

        tax_header = datasets['finance_taxes']['header']
        tax_rows = rows_of(datasets['finance_taxes'])
        self.assertTrue(any(row[tax_header.index('fiscal_position_ids')] for row in tax_rows))
        self.assertTrue(any(row[tax_header.index('original_tax_ids')] for row in tax_rows))

        partner_header = datasets['finance_partners']['header']
        partner_rows = rows_of(datasets['finance_partners'])
        partner_row = partner_rows[column(datasets['finance_partners'], partner_rows, 'id').index(partner.id)]
        self.assertEqual(partner_row[partner_header.index('property_account_position_id')], position.id)

        line_header = datasets['finance_move_lines']['header']
        line_rows = rows_of(datasets['finance_move_lines'])
        nature_line = bill.invoice_line_ids
        line_row = line_rows[column(datasets['finance_move_lines'], line_rows, 'id').index(nature_line.id)]
        self.assertEqual(line_row[line_header.index('liwan_purchase_nature')], 'service')

        exported_files, cursor, done = [], 0, False
        while not done:
            batch, cursor, done = datasets['finance_moves']['files'](cursor, 200)
            exported_files.extend(batch)
        self.assertIn((root_move.id, attachment), exported_files)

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


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceTenantExportZatca(LiwanZatcaCase):

    def test_the_zatca_xml_of_an_invoice_is_exported_byte_for_byte(self):
        self.onboarded_journal()
        sent = self.sale_invoice(self.b2c_buyer)
        self.assertEqual(self.submit(sent).json()['state'], 'accepted')
        self.env.invalidate_all()
        stored = self.env['account.move'].browse(sent['id']).edi_document_ids.attachment_id
        self.assertTrue(stored.raw.startswith(b'<Invoice'))
        files = datasets_by_key(self.env)['finance_moves']['files']
        exported = [attachment for move_id, attachment in files(sent['id'] - 1, 1)[0] if move_id == sent['id']]
        self.assertIn((stored.name, stored.raw), [(attachment.name, attachment.raw) for attachment in exported])
