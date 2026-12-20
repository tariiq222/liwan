# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, ChequeCase
from .common import MANAGER_PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceCheques(ChequeCase):

    def test_incoming_numbers_are_not_the_stock_outgoing_sequence(self):
        first = self.cheque()
        partner = self.env['res.partner'].create({'name': 'Second drawer', 'liwan_party': True})
        second = self.cheque(partner_id=partner.id)
        for cheque in (first, second):
            self.assertEqual(cheque['cheque_status'], 'in_hand')
            self.assertEqual(cheque['cheque_number'], 'ABC-01')
            self.assertFalse(self.env['account.payment'].browse(cheque['id']).check_number)
        self.answer('GET', f'{CHEQUES}/{first["id"]}')
        listing = self.answer('GET', f'{CHEQUES}?cheque_status=in_hand')
        self.assertEqual((listing['total'], {row['id'] for row in listing['items']}), (2, {first['id'], second['id']}))
        summary = self.answer('GET', f'{CHEQUES}/summary')
        self.assertEqual(summary['statuses']['in_hand'], {'count': 2, 'totals': [{'currency': 'SAR', 'amount': 200}]})
        self.assertTrue(summary['setup']['deposit_ready'])

    def test_direction_requires_transit_and_ascii_outgoing_number(self):
        for number in ('١٢٣', '1' * 19, 'A-1'):
            self.assertRefused(self.api('POST', CHEQUES, json=self.cheque_body('outbound', cheque_number=number)), 422, 'invalid', 'cheque_number')
        method = cheque_method(self.bank, 'outbound')
        method.payment_account_id = False
        result = self.api('POST', CHEQUES, json=self.cheque_body('outbound'))
        self.assertRefused(result, 422, 'cheque_account_not_reconcilable', 'journal_id')

    def test_posting_two_prenumbered_drafts_cannot_duplicate_the_same_number(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        first = self.cheque('outbound', cheque_number='016')
        second = self.cheque('outbound', cheque_number='00016')
        self.post_cheque(first)
        self.assertRefused(self.api('POST', f'{CHEQUES}/{second["id"]}/post', json={}), 422, 'invalid')
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{second["id"]}')['cheque_status'], 'draft')

    def test_branch_record_gate_uses_owning_company_after_visibility(self):
        branch = self.env['res.company'].create({'name': 'Cheque branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        settings = self.env['liwan.finance.settings']._liwan_ensure(branch)
        journal = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        cheque = self.env['account.payment'].with_company(branch).create({
            'liwan_is_cheque': True, 'liwan_cheque_number': '22', 'liwan_cheque_bank_name': 'Drawer Bank', 'amount': 100,
            'date': DAY, 'journal_id': journal.id, 'partner_id': self.partner.id,
            'payment_method_line_id': cheque_method(journal, 'inbound').id,
        })
        path = f'{CHEQUES}/{cheque.id}'
        self.assertRefused(self.api('GET', path), 404, 'not_found')
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'company_id': branch.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
        })
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        settings.module_cheques = False
        self.assertRefused(self.api('GET', path), 403, 'module_disabled')
        self.settings.module_cheques = False
        settings.module_cheques = True
        self.assertEqual(self.answer('GET', path)['id'], cheque.id)
        self.assertRefused(self.api('GET', CHEQUES), 403, 'module_disabled')

    def test_entitlement_is_checked_before_module_switch(self):
        self.settings.module_cheques = False
        set_probe_feature(self, 'finance.enabled', False)
        self.assertRefused(self.api('GET', CHEQUES), 403, 'feature_not_included')

    def test_foreign_cheque_and_deposit_detail_and_pdf_are_not_found(self):
        company = self.other_company
        self.env['liwan.finance.settings']._liwan_ensure(company).module_cheques = True
        receiving = self.env['account.journal'].with_company(company)._liwan_setup_cheque_journal()
        self.other_bank.set_bank_account('2931611900')
        cheque = self.env['account.payment'].with_company(company).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'amount': 100, 'date': DAY,
            'journal_id': self.other_bank.id, 'partner_id': self.vendor.id,
            'payment_method_line_id': cheque_method(self.other_bank, 'outbound').id, 'check_number': '00089',
        })
        # Create through an authorized user in the owning company to exercise the real model guard.
        role = self.env.ref('liwan_finance.role_finance_manager')
        self.manager.company_ids = [Command.link(company.id)]
        self.env['liwan.access.assignment']._liwan_access_create({'user_id': self.manager.id, 'company_id': company.id, 'role_id': role.id})
        deposit = self.env['account.check.deposit'].with_user(self.manager).with_company(company).create({
            'company_id': company.id, 'deposit_date': DAY, 'journal_id': receiving.id, 'bank_journal_id': self.other_bank.id,
        })
        for path in (f'{CHEQUES}/{cheque.id}', f'{DEPOSITS}/{deposit.id}'):
            self.assertRefused(self.api('GET', path), 404, 'not_found')
            self.assertRefused(self.api('GET', f'{path}/pdf'), 404, 'not_found')

    def test_incoming_cheque_moves_from_draft_to_cleared_with_the_partner_filter(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        partner = self.env['res.partner'].create({'name': 'Second drawer', 'liwan_party': True})
        draft = self.cheque(partner_id=partner.id)
        self.assertEqual(draft['cheque_status'], 'draft')
        posted = self.post_cheque(draft)
        self.assertEqual(posted['cheque_status'], 'in_hand')
        listing = self.answer('GET', f'{CHEQUES}?partner_id={partner.id}')
        self.assertEqual((listing['total'], [row['id'] for row in listing['items']]), (1, [draft['id']]))
        summary = self.answer('GET', f'{CHEQUES}/summary?partner_id={partner.id}')
        self.assertEqual((summary['statuses']['draft']['count'], summary['statuses']['in_hand']['count']), (0, 1))
        batch = self.deposit(posted)
        path = f'{DEPOSITS}/{batch["id"]}'
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{draft["id"]}')['cheque_status'], 'deposited')
        deposit = self.env['account.check.deposit'].browse(batch['id'])
        counterpart = deposit._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': 100, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 100, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{draft["id"]}')['cheque_status'], 'cleared')
        self.assertEqual(self.answer('GET', f'{CHEQUES}?cheque_status=cleared&partner_id={partner.id}')['total'], 1)
        self.assertRefused(self.api('POST', f'{CHEQUES}/{draft["id"]}/cancel', json={}), 422, 'cheque_already_cleared')

    def test_outgoing_cheque_moves_from_draft_to_issued_to_cleared(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        draft = self.cheque('outbound', cheque_number='00077')
        self.assertEqual(draft['cheque_status'], 'draft')
        posted = self.post_cheque(draft)
        self.assertEqual(posted['cheque_status'], 'issued')
        liquidity = self.env['account.payment'].browse(draft['id'])._seek_for_lines()[0]
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': liquidity.account_id.id, 'debit': 100, 'name': 'cheque cleared'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'credit': 100, 'name': 'cheque cleared'}),
            ],
        })
        matching.action_post()
        (liquidity | matching.line_ids.filtered(lambda line: line.account_id == liquidity.account_id)).reconcile()
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{draft["id"]}')['cheque_status'], 'cleared')
        self.assertRefused(self.api('POST', f'{CHEQUES}/{draft["id"]}/bounce', json={'bounce_date': DAY, 'reason': 'Too late'}),
                           422, 'cheque_already_cleared')

    def test_payment_routes_gate_check_printing_on_the_module(self):
        method = cheque_method(self.bank, 'outbound')
        body = {'payment_type': 'outbound', 'partner_id': self.vendor.id, 'amount': 50, 'payment_date': DAY,
                'journal_id': self.bank.id, 'payment_method_line_id': method.id}
        self.settings.module_cheques = False
        self.assertRefused(self.api('POST', '/api/v1/finance/payments/standalone', json=body), 403, 'module_disabled')
        self.settings.module_cheques = True
        created = self.answer('POST', '/api/v1/finance/payments/standalone', body, status=201)
        self.assertTrue(created['is_cheque'])
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{created["id"]}')['cheque_status'], 'issued')
        self.settings.payment_posting_mode = 'draft_then_post'
        plain = self.answer('POST', '/api/v1/finance/payments/standalone', {
            'payment_type': 'inbound', 'partner_id': self.partner.id, 'amount': 50, 'payment_date': DAY,
            'journal_id': self.receiving.id,
        }, status=201)
        self.assertFalse(plain['is_cheque'])
        self.settings.module_cheques = False
        self.assertRefused(self.api('PATCH', f'/api/v1/finance/payments/{plain["id"]}', json={
            'payment_method_line_id': cheque_method(self.receiving, 'outbound').id}), 403, 'module_disabled')

    def test_patch_clears_optional_outgoing_number_and_bank_but_keeps_incoming_required(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        outgoing = self.cheque('outbound', cheque_number='000123', cheque_bank_name='Custom Bank')
        out_path = f'{CHEQUES}/{outgoing["id"]}'
        self.assertEqual((outgoing['cheque_number'], outgoing['cheque_bank_name']), ('000123', 'Custom Bank'))
        cleared = self.answer('PATCH', out_path, {'cheque_number': None, 'cheque_bank_name': None})
        self.assertIsNone(cleared['cheque_number'])
        payment = self.env['account.payment'].browse(outgoing['id'])
        self.assertFalse(payment.check_number)
        self.assertFalse(payment.liwan_cheque_bank_name)
        self.assertEqual(cleared['cheque_bank_name'], self.bank.bank_id.name or self.bank.name)
        self.assertRefused(self.api('PATCH', out_path, json={'cheque_number': ''}), 422, 'invalid', 'cheque_number')
        self.assertRefused(self.api('PATCH', out_path, json={'cheque_bank_name': ''}), 422, 'invalid', 'cheque_bank_name')
        incoming = self.cheque()
        in_path = f'{CHEQUES}/{incoming["id"]}'
        self.assertRefused(self.api('PATCH', in_path, json={'cheque_number': None}), 422, 'invalid', 'cheque_number')
        self.assertRefused(self.api('PATCH', in_path, json={'cheque_bank_name': None}), 422, 'invalid', 'cheque_bank_name')
