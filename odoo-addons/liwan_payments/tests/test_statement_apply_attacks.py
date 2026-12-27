# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Attacks on the credit a net payment applies and on the settlement of a covered invoice."""
from odoo import Command
from odoo.tests import tagged

from .test_gateway_callbacks import captured_logs
from .test_statement_credit import StatementCreditCase


@tagged('post_install', '-at_install', 'liwan')
class TestStatementApplyAttacks(StatementCreditCase):

    def open_credit(self, payment):
        lines = payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.env.invalidate_all()
        return -sum(lines.mapped('amount_residual'))

    def test_a_second_net_payment_of_the_same_invoice_applies_nothing_and_logs_no_error(self):
        receipt = self.receipt(30.0)
        first = self.charged(self.invoice)
        first._set_error('declined')
        second = self.charged(self.invoice)
        self.settle(second)
        self.assert_paid(self.invoice)
        with captured_logs('odoo.addons.liwan_payments') as lines:
            self.settle(first)
        self.assertEqual(self.invoice.amount_residual, 0.0)
        self.assertEqual(self.open_credit(receipt), 0.0)
        self.assertEqual(self.open_credit(first.payment_id), 85.0)
        self.assertFalse([line for line in lines if 'was not applied' in line])

    def test_two_payments_of_one_invoice_spend_the_credit_once(self):
        receipt = self.receipt(150.0)
        second = self.other_invoice()
        first = self.charged(second)
        self.assertEqual((first.amount, first.liwan_statement_credit), (80.0, 35.0))
        first._set_error('declined')
        again = self.charged(second)
        self.settle(again)
        self.settle(first)
        self.assert_paid(second)
        # 150 less the 35 applied once: what covers the first invoice stays.
        self.assertEqual(self.open_credit(receipt), 115.0)
        self.assertEqual(self.open_credit(first.payment_id), 80.0)

    def test_settlement_of_a_foreign_invoice_is_the_uniform_404_and_touches_nothing(self):
        mine = self.receipt(500.0)
        foreign = self.invoice_for(self.other_customer)
        theirs = self.receipt(115.0, self.other_customer)
        bill = self.customer_invoice(move_type='out_refund', amount=1.0)
        draft = self.customer_invoice(post=False)
        responses = [self.settle_by_credit(document) for document in (foreign, bill, draft)]
        responses.append(self.send(f'/invoices/{2 ** 31}/settlement'))
        responses.append(self.send(f'/invoices/{self.invoice.id}/settlement', (self.statement, 'wrong-token')))
        for response in responses:
            self.assert_error(response, 404, 'not_found')
        self.assertEqual(len({response.content for response in responses}), 1)
        self.assertEqual(foreign.amount_residual, 115.0)
        self.assertEqual(self.invoice.amount_residual, 115.0)
        self.assertEqual(self.open_credit(theirs), 115.0)
        self.assertEqual(self.open_credit(mine), 500.0)

    def test_another_customers_credit_closes_nothing(self):
        theirs = self.receipt(500.0, self.other_customer)
        other_root = self.receipt(500.0, company=self.second_root)
        self.assert_error(self.settle_by_credit(), 409, 'credit_unavailable')
        self.assertEqual(self.invoice.amount_residual, 115.0)
        self.assertEqual((self.open_credit(theirs), self.open_credit(other_root)), (500.0, 500.0))

    def test_settlement_of_an_invoice_of_a_read_only_branch_changes_nothing(self):
        receipt = self.receipt(115.0)
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'settle-ro', 'company_id': self.invoice.company_id.id, 'operation_id': 'op-ro', 'read_only': True,
        })
        response = self.settle_by_credit()
        self.assertIn(response.status_code, (403, 404, 409, 422), response.text)
        self.assertEqual(self.invoice.amount_residual, 115.0)
        self.assertEqual(self.open_credit(receipt), 115.0)

    def test_an_older_credit_note_does_not_keep_the_customer_from_closing_with_money(self):
        """A note of 115 is the oldest credit and a later receipt of 115 is money: the page says covered."""
        paid = self.other_invoice()
        self.pay_online(paid)
        self.note_on(paid)
        receipt = self.receipt(115.0, date='2027-01-15')
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['settleable']), ('covered', True), page)
        self.assertEqual(self.open_credit(receipt), 115.0)

    def test_an_installment_invoice_takes_the_credit_once(self):
        term = self.env['account.payment.term'].create({'name': 'Half', 'line_ids': [
            Command.create({'value': 'percent', 'value_amount': 50, 'nb_days': 0}),
            Command.create({'value': 'percent', 'value_amount': 50, 'nb_days': 30}),
        ]})
        document = self.customer_invoice(post=False)
        document.invoice_date_due = False
        document.invoice_payment_term_id = term
        document.action_post()
        self.invoice.button_draft()
        first, second = self.receipt(40.0), self.receipt(40.0)
        transaction = self.charged(document)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (35.0, 80.0))
        self.settle(transaction)
        self.assert_paid(document)
        self.assertEqual((self.open_credit(first), self.open_credit(second)), (0.0, 0.0))
