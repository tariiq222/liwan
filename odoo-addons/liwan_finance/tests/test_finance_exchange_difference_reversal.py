# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, SETTINGS, ChequeCase
from .write_common import PASSWORD

BILLED = '2026-10-01'
PAYMENTS = '/api/v1/finance/payments'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceExchangeDifferenceReversal(ChequeCase):
    """Undoing a settlement made at another rate than its document reverses the rate difference entry as a system entry."""

    def setUp(self):
        super().setUp()
        self.usd = self.env.ref('base.USD')
        self.usd.active = True
        for day, rate in ((BILLED, 0.25), (DAY, 0.2)):
            self.env['res.currency.rate'].create({'name': day, 'rate': rate, 'currency_id': self.usd.id, 'company_id': self.company.id})
        # Posting a payment depends on managing it: this is the least a payment poster holds, and no entries right.
        self.poster = self.user_with('rate_difference_poster', ('finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post'))

    def exchange_moves(self, invoice):
        partials = (invoice.line_ids.matched_debit_ids | invoice.line_ids.matched_credit_ids)
        return partials.exchange_move_id

    def issued_usd_cheque(self):
        self.bank.currency_id = self.usd
        bill = self.invoice_without_vat(move_type='in_invoice', currency_id=self.usd.id, invoice_date=BILLED)
        cheque = self.invoice_cheque(bill, self.bank, cheque_number='00041')
        self.assertTrue(self.exchange_moves(bill))
        return bill, cheque

    def usd_payment(self):
        invoice = self.invoice_without_vat(currency_id=self.usd.id, invoice_date=BILLED)
        body = self.pay_body([{'id': invoice.id, 'amount_residual': invoice.amount_residual}], payment_date=DAY)
        payment = self.answer('POST', PAYMENTS, body, status=201)
        self.assertTrue(self.exchange_moves(invoice))
        return invoice, payment

    def assert_reversed(self, exchange):
        reversal = exchange.reversal_move_ids
        self.assertEqual(reversal.mapped('state'), ['posted'])
        self.assertTrue(all(line.reconciled for line in reversal.line_ids.filtered(lambda line: line.account_id.reconcile)))

    def act_as(self, user):
        self.authenticate(user.login, PASSWORD)

    def test_bouncing_a_cheque_settled_at_another_rate(self):
        bill, cheque = self.issued_usd_cheque()
        exchange = self.exchange_moves(bill)
        self.act_as(self.poster)
        self.assertEqual(self.return_cheque(cheque)['cheque_status'], 'bounced')
        self.assertEqual(bill.amount_residual, 100)
        self.assert_reversed(exchange)

    def test_cancelling_a_cheque_settled_at_another_rate(self):
        bill, cheque = self.issued_usd_cheque()
        exchange = self.exchange_moves(bill)
        self.act_as(self.poster)
        self.answer('POST', f'{CHEQUES}/{cheque["id"]}/cancel', {})
        self.assertEqual(bill.amount_residual, 100)
        self.assert_reversed(exchange)

    def test_cancelling_a_payment_settled_at_another_rate(self):
        invoice, payment = self.usd_payment()
        exchange = self.exchange_moves(invoice)
        self.act_as(self.poster)
        self.answer('POST', f'{PAYMENTS}/{payment["id"]}/cancel', {})
        self.assertEqual(invoice.amount_residual, 100)
        self.assert_reversed(exchange)

    def test_unallocating_a_payment_settled_at_another_rate(self):
        invoice, payment = self.usd_payment()
        exchange = self.exchange_moves(invoice)
        self.act_as(self.poster)
        self.answer('POST', f'{PAYMENTS}/{payment["id"]}/unallocate', {})
        self.assertEqual(invoice.amount_residual, 100)
        self.assert_reversed(exchange)

    def test_the_reversal_is_not_an_entry_under_entry_segregation(self):
        bill, cheque = self.issued_usd_cheque()
        exchange = self.exchange_moves(bill)
        settings = self.answer('GET', SETTINGS)
        self.answer('PATCH', SETTINGS, {'revision': settings['revision'], 'modules': {'approvals': True}})
        self.answer('PATCH', SETTINGS, {'revision': self.answer('GET', SETTINGS)['revision'],
                                        'policy': {'entry': {'segregation': 'creator_cannot_post'}}})
        self.act_as(self.poster)
        self.assertEqual(self.return_cheque(cheque)['cheque_status'], 'bounced')
        self.assert_reversed(exchange)

    def test_the_reversal_keeps_the_lock_date(self):
        bill, cheque = self.issued_usd_cheque()
        exchange = self.exchange_moves(bill)
        self.force_lock(DAY)
        self.act_as(self.poster)
        self.return_cheque(cheque, '2026-10-20')
        self.assert_reversed(exchange)
        self.assertGreater(str(exchange.reversal_move_ids.date), DAY)

    def test_an_ordinary_entry_still_needs_the_entries_right(self):
        entry = self.env['account.move'].with_company(self.company).create({
            'journal_id': self._journal(self.company, 'general').id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 10, 'name': 'manual'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'credit': 10, 'name': 'manual'}),
            ],
        })
        entry.action_post()
        user_entry = entry.with_user(self.poster)
        with self.assertRaises(AccessError):
            reversal = user_entry._reverse_moves([{'date': DAY}], cancel=True)
            reversal.action_post()
