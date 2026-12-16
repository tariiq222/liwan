# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, ChequeCase


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeBounce(ChequeCase):

    def test_bounce_received_cheque_reopens_invoice_in_open_period(self):
        invoice = self.invoice_without_vat()
        cheque = self.invoice_cheque(invoice, self.receiving, cheque_number='CA-11', cheque_bank_name='Drawer Bank')
        self.assertEqual(invoice.amount_residual, 0)
        self.force_lock(DAY)
        path = f'{CHEQUES}/{cheque["id"]}/bounce'
        self.assertRefused(self.api('POST', path, json={'bounce_date': '2026-10-18', 'reason': 'Returned'}), 422, 'invalid', 'bounce_date')
        self.assertRefused(self.api('POST', path, json={'bounce_date': DAY, 'reason': 'Returned'}), 422, 'period_locked', 'bounce_date')
        result = self.return_cheque(cheque, '2026-10-20')
        self.assertEqual(result['cheque_status'], 'bounced')
        self.assertEqual(invoice.amount_residual, 100)
        payment = self.env['account.payment'].browse(cheque['id'])
        reversal = payment.liwan_cheque_bounced_move_id
        self.assertEqual(reversal._liwan_posting_kind().name, 'check_bounce')
        entry = f'/api/v1/finance/entries/{reversal.id}'
        self.assertEqual(self.answer('GET', entry)['allowed_actions'], [])
        self.assertRefused(self.api('POST', f'{entry}/reset-to-draft', json={}), 404, 'not_found')
        self.assertTrue(all(payment.move_id.line_ids.mapped('reconciled')))
        for action in ('cancel', 'reset-to-draft', 'unallocate'):
            self.assertRefused(self.api('POST', f'/api/v1/finance/payments/{payment.id}/{action}', json={}), 422, 'cheque_bounced')
        self.assertRefused(self.api('POST', path, json={'bounce_date': '2026-10-20', 'reason': 'Returned twice'}), 422, 'cheque_bounced')
        self.assertEqual(self.env['account.move'].search_count([('liwan_bounced_payment_id', '=', payment.id)]), 1)

    def test_bounce_deposited_cheque_preserves_other_cheques(self):
        invoice = self.invoice_without_vat()
        cheque = self.invoice_cheque(invoice, self.receiving, cheque_number='B-4', cheque_bank_name='Drawer Bank')
        sibling = self.cheque()
        draft = self.deposit(cheque, sibling)
        deposit_path = f'{DEPOSITS}/{draft["id"]}'
        self.answer('POST', f'{deposit_path}/validate', {})
        result = self.return_cheque(cheque)
        self.assertEqual(invoice.amount_residual, 100)
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{sibling["id"]}')['cheque_status'], 'deposited')
        original = self.env['account.check.deposit'].browse(draft['id'])._liwan_deposit_counterpart()
        returned = self.env['account.move'].browse(result['bounced_move']['id']).line_ids.filtered(lambda line: line.account_id == original.account_id)
        self.assertEqual(original.balance + returned.balance, 100)
        self.assertRefused(self.api('POST', f'{deposit_path}/reset-to-draft', json={}), 422, 'deposit_has_bounced_cheques')

    def test_bounce_issued_cheque_preserves_exact_foreign_currency(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create([
            {'name': DAY, 'rate': 0.25, 'currency_id': usd.id, 'company_id': self.company.id},
            {'name': '2026-10-23', 'rate': 0.125, 'currency_id': usd.id, 'company_id': self.company.id},
        ])
        self.bank.currency_id = usd
        invoice = self.invoice_without_vat(move_type='in_invoice', currency_id=usd.id, invoice_date=DAY)
        cheque = self.invoice_cheque(invoice, self.bank, cheque_number='00022')
        self.assertEqual(cheque['cheque_status'], 'issued')
        result = self.return_cheque(cheque, '2026-10-23')
        self.assertEqual(invoice.amount_residual, 100)
        payment = self.env['account.payment'].browse(cheque['id'])
        reversal = self.env['account.move'].browse(result['bounced_move']['id'])
        for line in payment.move_id.line_ids:
            reverse = reversal.line_ids.filtered(lambda row: row.account_id == line.account_id)
            self.assertEqual((reverse.balance, reverse.amount_currency), (-line.balance, -line.amount_currency))
        self.assertFalse((reversal.line_ids.matched_debit_ids | reversal.line_ids.matched_credit_ids).exchange_move_id)

    def test_bounce_early_discount_restores_full_invoice(self):
        term = self.env['account.payment.term'].with_company(self.company).create({
            'name': '5% early', 'company_id': self.company.id, 'early_discount': True, 'discount_percentage': 5,
            'discount_days': 10, 'early_pay_discount_computation': 'excluded',
            'line_ids': [Command.create({'value': 'percent', 'value_amount': 100, 'nb_days': 30})],
        })
        invoice = self.invoice_without_vat(invoice_payment_term_id=term.id)
        cheque = self.invoice_cheque(invoice, self.receiving, amount=95, cheque_number='EPD', cheque_bank_name='Drawer Bank')
        self.assertEqual(invoice.amount_residual, 0)
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual(sorted(payment.move_id.line_ids.mapped('balance')), [-100, 5, 95])
        self.return_cheque(cheque)
        self.assertEqual(invoice.amount_residual, 100)
        self.assertEqual(sorted(payment.liwan_cheque_bounced_move_id.line_ids.mapped('balance')), [-95, -5, 100])
