# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, ChequeCase
from .write_common import PASSWORD


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeDeposits(ChequeCase):

    def test_deposit_book_reset_and_clear_without_entries_post(self):
        data = self.cheque()
        draft = self.deposit(data)
        path = f'{DEPOSITS}/{draft["id"]}'
        poster = self.user_with('cheque_deposit_poster', ('finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post'))
        self.authenticate(poster.login, PASSWORD)
        batch = self.env['account.check.deposit'].browse(draft['id'])
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')
        self.assertEqual(batch.move_id._liwan_posting_kind().name, 'check_deposit')
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{data["id"]}')['cheque_status'], 'deposited')
        self.assertRefused(self.api('DELETE', path), 422, 'invalid_state')
        self.assertEqual(self.answer('POST', f'{path}/reset-to-draft', {})['state'], 'draft')
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')
        counterpart = batch._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': 100, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 100, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        self.assertTrue(self.answer('GET', path)['cleared'])
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{data["id"]}')['cheque_status'], 'cleared')
        self.assertRefused(self.api('POST', f'{path}/reset-to-draft', json={}), 422, 'deposit_already_cleared')
        self.assertEqual(self.answer('GET', DEPOSITS)['total'], 1)

    def test_refuses_empty_and_locked_batches_and_deletes_drafts(self):
        draft = self.deposit()
        path = f'{DEPOSITS}/{draft["id"]}'
        self.assertRefused(self.api('POST', f'{path}/validate', json={}), 422, 'empty_deposit')
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        cheque = self.cheque()
        draft = self.deposit(cheque)
        self.force_lock(DAY)
        self.assertRefused(self.api('POST', f'{DEPOSITS}/{draft["id"]}/validate', json={}), 422, 'period_locked')

    def test_deposit_slip_renders_owning_cheque_without_writes(self):
        cheque = self.cheque(cheque_number='SLIP-24')
        deposit = self.deposit(cheque)
        report_name = 'account_check_deposit.report_account_check_deposit'
        reports = self.env['ir.actions.report']
        html = reports.with_context(liwan_report_lang='ar')._render_qweb_html(report_name, [deposit['id']])[0]
        self.assertIn(b'SLIP-24', html)
        self.assertIn('إيداع الشيكات'.encode(), html)
        path = f'{DEPOSITS}/{deposit["id"]}/pdf?lang=ar'
        with patch.object(type(reports), '_render_qweb_pdf', return_value=(b'%PDF-deposit-test', 'pdf')):
            result = self.api('GET', path)
            self.assertEqual((result.status_code, result.content), (200, b'%PDF-deposit-test'))
        with patch.object(type(reports), '_render_qweb_pdf', side_effect=OSError('test renderer failure')):
            self.assertRefused(self.api('GET', path), 503, 'pdf_unavailable')
        self.assertEqual(self.env['account.check.deposit'].browse(deposit['id']).state, 'draft')
