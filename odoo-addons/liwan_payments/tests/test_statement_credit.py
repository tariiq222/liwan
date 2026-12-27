# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer's credit on the statement: what counts, what each "pay" charges, what a net payment then applies in the
ledger, and the paths it never touches."""
from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import Command, fields
from odoo.exceptions import LockError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import PAYMOB_CREDENTIALS, LiwanOrderCase, branch_values
from .test_payer import INVOICE_KEYS
from .test_refunds import LiwanRefundCase
from .test_statement import StatementBooksCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.models.statement_service import (
    GATEWAY_LIMIT,
    GATEWAY_SCOPE,
)


class StatementCreditCase(StatementBooksCase):
    """The customer's 115 SAR invoice, and the ways a credit reaches its ledger."""

    def balances(self, link=None):
        """``{currency: (amount due, credit)}`` of the first screen."""
        return {row['currency']: (row['amount_due'], row['credit']) for row in self.portal(link=link).json()['balances']}

    def assert_account(self, due, credit, link=None):
        self.assertEqual(self.balances(link), {'SAR': (due, credit)})

    def receipt(self, amount, partner=None, company=None, **values):
        partner = partner or self.customer
        if company:
            partner.with_company(company).property_account_receivable_id = self.books[company]['asset_receivable']
        return self.payment_in(company or self.root, partner, amount=amount, **values)

    def entry(self, *items, post=True):
        """A posted entry with one receivable item per ``(partner, signed SAR amount)``; a negative one is a credit."""
        sar = self.env.ref('base.SAR').id
        counterpart = self.env['account.account'].search([
            ('company_ids', 'in', self.root.ids), ('account_type', '=', 'income'),
        ], limit=1)
        move = self.env['account.move'].create({'move_type': 'entry', 'date': '2026-11-01', 'line_ids': [
            *(Command.create({
                'account_id': partner.property_account_receivable_id.id, 'partner_id': partner.id, 'currency_id': sar,
                'amount_currency': amount,
            }) for partner, amount in items),
            Command.create({
                'account_id': counterpart.id, 'currency_id': sar, 'amount_currency': -sum(amount for _partner, amount in items),
            }),
        ]})
        if post:
            move.action_post()
        return move

    def note_on(self, document, amount=None):
        """A posted credit note of ``document``, for ``amount`` of it when given."""
        note = document._reverse_moves([document._liwan_reversal_values()])
        if amount is not None:
            note.invoice_line_ids.price_unit = amount
        note.action_post()
        return note

    def other_invoice(self, due='2026-12-27'):
        """A second 115 SAR invoice of the customer, due after the first one by default."""
        document = self.customer_invoice()
        document.invoice_date_due = due
        return document

    def charged(self, document, link=None):
        """Start the payment of ``document`` from the statement: the amount of the one transaction it created."""
        before = document.transaction_ids
        response = self.start(document, link)
        self.assertEqual(response.status_code, 200, response.text)
        started = document.transaction_ids - before
        self.assertEqual(len(started), 1)
        return started

    def settle(self, transaction):
        transaction._set_done()
        transaction._post_process()
        self.env.invalidate_all()

    def assert_paid(self, documents):
        for document in documents:
            self.assertEqual(document.amount_residual, 0.0)
            self.assertIn(document.payment_state, ('paid', 'in_payment'))


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditLedger(StatementCreditCase):
    """What on the customer's ledger is a credit."""

    def test_the_remainder_of_an_overpayment_is_a_credit(self):
        document = self.other_invoice()
        self.allocate(self.receipt(165.0), document)
        self.assert_account(65.0, 50.0)

    def test_an_open_credit_note_is_a_credit(self):
        self.customer_invoice(50.0, move_type='out_refund')
        self.assert_account(65.0, 50.0)

    def test_a_note_of_an_open_invoice_lowers_that_invoice_and_is_not_deducted_again(self):
        self.note_on(self.invoice, 50.0)
        self.assertEqual(self.invoice.amount_residual, 65.0)
        self.assert_account(65.0, 0.0)

    def test_a_note_of_a_paid_invoice_is_a_credit(self):
        paid = self.other_invoice()
        self.pay_online(paid)
        self.note_on(paid, 50.0)
        self.assert_account(65.0, 50.0)

    def test_an_opening_entry_and_a_bank_line_are_credits(self):
        self.entry((self.customer, -20.0))
        self.assert_account(95.0, 20.0)
        journal = self.env['account.journal'].search([('company_id', '=', self.root.id), ('type', '=', 'bank')], limit=1)
        line = self.env['account.bank.statement.line'].create({
            'journal_id': journal.id, 'payment_ref': 'Transfer', 'date': '2026-11-02', 'partner_id': self.customer.id,
            'amount': 30.0, 'counterpart_account_id': self.customer.property_account_receivable_id.id,
            **({'foreign_currency_id': self.env.ref('base.SAR').id, 'amount_currency': 30.0}
               if (journal.currency_id or self.root.currency_id) != self.env.ref('base.SAR') else {}),
        })
        self.assertEqual(line.move_id.state, 'posted')
        self.assert_account(65.0, 50.0)

    def test_an_entry_shared_by_customers_gives_each_its_own_item(self):
        self.entry((self.customer, -20.0), (self.other_customer, -70.0))
        self.assert_account(95.0, 20.0)
        self.assert_account(0.0, 70.0, self.statement_link(self.other_customer))

    def test_an_item_matched_with_another_customer_does_not_hide_the_rest_of_its_entry(self):
        shared = self.entry((self.customer, -20.0), (self.other_customer, -70.0))
        foreign = self.invoice_for(self.other_customer)
        item = shared.line_ids.filtered(lambda line: line.partner_id == self.other_customer)
        (item | foreign.line_ids.filtered(lambda line: line.account_id == item.account_id)).reconcile()
        self.assert_account(95.0, 20.0)

    def test_a_refund_paid_out_and_an_opening_debt_use_the_credit_up(self):
        self.receipt(50.0)
        self.receipt(20.0, payment_type='outbound')
        self.assert_account(85.0, 30.0)
        self.entry((self.customer, 40.0))
        self.assert_account(115.0, 0.0)

    def test_a_draft_counts_for_nothing(self):
        self.customer_invoice(50.0, move_type='out_refund', post=False)
        self.entry((self.customer, -20.0), post=False)
        self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.customer.id, 'amount': 5.0,
        })
        self.assert_account(115.0, 0.0)

    def test_a_rejected_or_cancelled_receipt_is_no_credit(self):
        for end, state in (('action_reject', 'rejected'), ('action_cancel', 'canceled')):
            with self.subTest(state=state):
                receipt = self.receipt(50.0)
                self.assert_account(65.0, 50.0)
                getattr(receipt, end)()
                self.env.flush_all()
                self.assertEqual(receipt.state, state)
                self.assert_account(115.0, 0.0)

    def test_a_payment_on_its_way_is_no_credit(self):
        paid = self.other_invoice()
        self.pay_online(paid)
        late = self.paymob_transaction(115.0, invoice_ids=[Command.set(paid.ids)])
        late._set_pending()
        self.assert_account(115.0, 0.0)
        self.settle(late)
        self.assert_account(0.0, 115.0)

    def test_a_receipt_that_settled_another_customers_invoice_is_nobodys_credit(self):
        contact, new_customer = self.moving_contact()
        document = self.invoice_for(self.other_customer)
        self.allocate(self.receipt(500.0, contact), document)
        old, new = self.statement_link(self.other_customer), self.statement_link(new_customer)
        self.assert_account(0.0, 385.0, old)
        contact.parent_id = new_customer
        self.assertEqual((self.balances(old), self.balances(new)), ({}, {}))

    def test_a_payment_or_a_note_of_another_customers_document_is_nobodys_credit(self):
        foreign = self.invoice_for(self.other_customer)
        self.pay_online(foreign)
        self.receipt(50.0).invoice_ids = foreign
        self.assert_account(115.0, 0.0)
        draft = self.customer_invoice(30.0, move_type='out_refund', post=False)
        note = draft.copy({'reversed_entry_id': foreign.id, 'invoice_date': draft.invoice_date})
        note.action_post()
        self.assertEqual(note.amount_residual, 30.0)
        self.assert_account(115.0, 0.0)

    def test_the_credit_of_a_branch_counts_and_another_roots_or_customers_does_not(self):
        self.receipt(10.0, company=self.branch)
        self.receipt(20.0, company=self.second_root)
        self.receipt(40.0, self.other_customer)
        self.assert_account(105.0, 10.0)
        self.assert_account(0.0, 20.0, self.statement_link(self.customer, self.second_root))

    def test_a_credit_is_spent_in_its_own_currency_only(self):
        currency = self.env.ref('base.EUR')
        currency.active = True
        self.receipt(50.0, currency_id=currency.id)
        self.assertEqual(self.balances(), {'EUR': (0.0, 50.0), 'SAR': (115.0, 0.0)})

    def test_a_credit_with_no_open_invoice_is_shown(self):
        self.receipt(50.0, self.other_customer)
        self.assert_account(0.0, 50.0, self.statement_link(self.other_customer))

    def test_a_credit_above_the_due_leaves_zero_due(self):
        self.receipt(500.0)
        self.assert_account(0.0, 500.0)


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditOrders(LiwanRefundCase):
    """The money of an online order waits for the order's own invoice; what is given back beyond it is a refund."""

    def account(self):
        """``(amount due, credit)`` of the customer in SAR, nothing owed and no credit being ``(0, 0)``."""
        self.env.flush_all()
        self.env.invalidate_all()
        balances = self.service_api._liwan_statement_account(self.statement_link()[0]).balances
        return next(((due, credit) for _currency, due, credit in balances), (0.0, 0.0))

    def cancelled_and_paid(self, *orders):
        """One late payment of 115 for every one of the cancelled ``orders``: a receipt nothing will invoice."""
        documents = self.env['sale.order'].union(*orders)
        self.service_api._liwan_request_cancel(documents)
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(documents.ids)])
        tx._set_done()
        tx._post_process()
        return tx

    def test_the_receipt_of_an_order_and_its_refund_are_no_credit_and_eat_none(self):
        self.customer_invoice(15.0, move_type='out_refund')
        self.assertEqual(self.account(), (100.0, 15.0))
        order = self.online_order()
        self.cancelled_and_paid(order)
        self.assertEqual(self.account(), (100.0, 15.0), 'the receipt is held for the order')
        self.record(order, 115.0, 'PMB-C-1')
        self.assertFalse(self.credit_notes(order))
        self.assertEqual(self.account(), (100.0, 15.0), 'the unmatched pair nets to zero')

    def test_a_note_staff_posted_before_the_order_was_refunded_is_no_credit_after_it(self):
        """The refund finds nothing left to credit and stays open, so it must use up the note the customer was given."""
        order = self.paid_order()
        invoice = order.invoice_ids
        invoice._reverse_moves([invoice._liwan_reversal_values()]).action_post()
        self.assertEqual(self.account(), (0.0, 115.0))
        self.service_api._liwan_request_cancel(order)
        self.record(order, 115.0, 'PMB-C-2')
        self.assertEqual(len(self.credit_notes(order)), 1, 'no second note')
        self.assertEqual(self.account(), (115.0, 0.0))

    def test_the_payment_of_several_orders_is_counted_once(self):
        first, second = self.online_order(), self.online_order()
        tx = self.cancelled_and_paid(first, second)
        self.assertEqual(tx.sale_order_ids, first | second)
        self.assertEqual(self.account(), (115.0, 0.0))
        self.customer_invoice(200.0, move_type='out_refund')
        for amount, credit in ((115.0, 200.0), (30.0, 170.0)):
            refund = tx._create_child_transaction(amount, is_refund=True)
            refund._set_done()
            refund._post_process()
            self.assertEqual(self.account(), (0.0, credit), 'only what was given back beyond the receipt reduces the credit')


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditCharge(StatementCreditCase):
    """What "pay" on the statement charges: the invoice less its part of the credit."""

    def rows(self):
        """``{invoice id: (credit, amount due, status)}`` of the open list, checked against each invoice's own page."""
        rows = {item['id']: (item['credit'], item['amount_due'], item['status']) for item in self.items('/invoices', open='true')}
        for invoice_id, row in rows.items():
            page = self.portal(f'/invoices/{invoice_id}').json()
            self.assertEqual((page['credit'], page['amount_due'], page['status']), row)
        return rows

    def test_one_invoice_is_charged_the_net(self):
        self.receipt(50.0)
        self.assertEqual(self.rows(), {self.invoice.id: (50.0, 65.0, 'payable')})
        transaction = self.charged(self.invoice)
        self.assertEqual((transaction.amount, transaction.partner_id), (65.0, self.customer))
        self.settle(transaction)
        self.assert_paid(self.invoice)
        self.assertEqual((self.balances(), self.rows()), ({}, {}))

    def test_a_settled_net_payment_is_confirmed_with_its_receipt(self):
        self.receipt(50.0)
        self.assertIsNone(self.portal(f'/invoices/{self.invoice.id}').json()['receipt'])
        transaction = self.charged(self.invoice)
        self.settle(transaction)
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['credit'], page['amount_due']), ('paid', 115.0, 0.0, 0.0))
        self.assertEqual((page['receipt']['reference'], page['receipt']['amount']), (transaction.reference, 65.0))
        self.assertEqual(self.api('GET', self.summary_url()).json()['receipt'], page['receipt'])

    def test_a_covered_invoice_an_online_payment_settles_in_part_shows_its_receipt(self):
        payment = self.pay_online(self.invoice, 65.0)
        self.receipt(50.0)
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['credit'], page['amount_due']), ('covered', 65.0, 50.0, 0.0))
        self.assertEqual(page['receipt']['reference'], payment.payment_transaction_id.reference)
        # The invoice's own link still asks for the rest, so it confirms nothing.
        self.assertIsNone(self.api('GET', self.summary_url()).json()['receipt'])

    def test_a_payment_that_settles_the_invoice_no_more_shows_no_receipt_on_it(self):
        payment = self.pay_online(self.invoice, 65.0)
        self.receipt(50.0)
        payment.move_id.line_ids.remove_move_reconcile()
        self.env.invalidate_all()
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['credit']), ('covered', 0.0, 115.0))
        self.assertIsNone(page['receipt'])

    def test_a_payment_booked_on_another_customer_shows_no_receipt(self):
        """The payer's contact moved: the ledger books the payment on another customer than the invoice it settles."""
        payment = self.pay_online(self.invoice, 65.0)
        self.receipt(50.0)
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE account_move_line SET partner_id = %s WHERE move_id = %s',
            [self.other_customer.id, payment.move_id.id],
        )
        self.env.invalidate_all()
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['receipt']), ('covered', 65.0, None))

    def test_an_invoice_covered_without_an_online_payment_has_no_receipt(self):
        self.receipt(115.0)
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['receipt']), ('covered', None))

    def test_two_invoices_share_one_credit_whichever_is_paid_first(self):
        for order in ((0, 1), (1, 0)):
            with self.subTest(order=order):
                partner = self.env['res.partner'].create({'name': 'Two invoices', 'is_company': True})
                documents = self.invoice_for(partner) | self.invoice_for(partner)
                link = self.statement_link(partner)
                self.receipt(50.0, partner)
                self.assert_account(180.0, 50.0, link)
                charges = {}
                for index in order:
                    transaction = self.charged(documents[index], link)
                    charges[index] = transaction.amount
                    self.settle(transaction)
                self.assertEqual(charges, {0: 65.0, 1: 115.0})
                self.assert_paid(documents)
                self.assertEqual(self.balances(link), {})

    def test_a_credit_larger_than_the_first_invoice_goes_on_to_the_next(self):
        second = self.other_invoice()
        self.receipt(150.0)
        self.assert_account(80.0, 150.0)
        self.assertEqual(self.rows(), {self.invoice.id: (115.0, 0.0, 'covered'), second.id: (35.0, 80.0, 'payable')})

    def test_two_checkouts_open_together_add_up_to_the_net(self):
        second = self.other_invoice()
        self.receipt(50.0)
        charges = [self.charged(second).amount, self.charged(self.invoice).amount]
        self.assertEqual(charges, [115.0, 65.0])
        self.assert_account(180.0, 50.0)

    def test_the_credit_goes_to_the_oldest_due_invoice_first(self):
        earlier = self.other_invoice(due='2026-11-01')
        self.receipt(50.0)
        self.assertEqual(self.rows(), {earlier.id: (50.0, 65.0, 'payable'), self.invoice.id: (0.0, 115.0, 'payable')})

    def test_a_full_payment_on_its_way_leaves_the_credit_to_the_next_invoice(self):
        second = self.other_invoice()
        self.receipt(50.0)
        by_link = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)])
        self.assertEqual(self.charged(second).amount, 65.0)
        self.settle(by_link)
        self.assertEqual(self.rows(), {second.id: (50.0, 65.0, 'payable')})

    def test_a_net_payment_on_its_way_keeps_its_part_of_the_credit(self):
        second = self.other_invoice()
        self.receipt(50.0)
        self.charged(self.invoice)._set_pending()
        self.assertEqual(self.rows(), {self.invoice.id: (50.0, 65.0, 'processing'), second.id: (0.0, 115.0, 'payable')})
        self.assertEqual(self.charged(second).amount, 115.0)

    def test_an_invoice_the_credit_covers_takes_no_payment(self):
        self.receipt(115.0)
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['credit'], page['amount_due'], page['options']), ('covered', 115.0, 0.0, []))
        self.assert_error(self.start(), 409, 'not_payable')
        self.assertFalse(self.invoice.transaction_ids)
        self.assertEqual(self.gateway.sent, [])

    def test_a_covered_invoice_past_its_due_date_is_not_overdue(self):
        self.receipt(115.0)
        self.invoice.invoice_date_due = '2026-11-01'
        self.assertFalse(self.items('/invoices', open='true')[0]['overdue'])

    def test_the_charge_is_what_is_due_when_pay_is_pressed_not_when_the_page_was_read(self):
        self.assertEqual(self.rows()[self.invoice.id][:2], (0.0, 115.0))
        receipt = self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.assertEqual(transaction.amount, 65.0)
        transaction._set_canceled()
        self.assertEqual(self.rows()[self.invoice.id][:2], (50.0, 65.0))
        self.allocate(receipt, self.invoice)
        self.assertEqual(self.charged(self.invoice).amount, 65.0, 'the credit is in the residual now, not deducted twice')

    def test_a_second_start_of_the_net_is_refused(self):
        self.receipt(50.0)
        self.assertEqual(self.charged(self.invoice).amount, 65.0)
        self.assert_error(self.start(), 409, 'payment_in_progress')
        self.assertEqual(len(self.invoice.transaction_ids), 1)

    def test_a_net_the_gateway_refuses_starts_nothing(self):
        self.receipt(114.99)

        def refuse(_path, _body):
            message = 'amount is below the minimum'
            raise UserError(message)
        self.gateway.on('POST', '/intention/', refuse)
        self.assertEqual(self.rows()[self.invoice.id], (114.99, 0.01, 'payable'))
        self.assert_error(self.start(), 422, 'payment_unavailable')
        self.assertFalse(self.invoice.transaction_ids.filtered(lambda tx: tx.state != 'error'))

    def test_a_gateways_maximum_is_compared_with_the_net(self):
        self.moyasar.sudo().state = 'disabled'
        self.paymob.sudo().maximum_amount = 100.0
        self.assertEqual(self.portal(f'/invoices/{self.invoice.id}').json()['options'], [])
        self.assert_error(self.start(), 422, 'payment_unavailable')
        self.receipt(50.0)
        self.assertTrue(self.portal(f'/invoices/{self.invoice.id}').json()['options'])
        self.assertEqual(self.charged(self.invoice).amount, 65.0)

    def test_the_invoices_own_link_asks_for_the_whole_residual_and_tells_nothing_of_the_credit(self):
        self.receipt(50.0)
        body = self.api('GET', self.summary_url()).json()
        self.assertEqual(set(body), INVOICE_KEYS)
        self.assertEqual((body['amount_due'], body['status']), (115.0, 'payable'))
        started = self.api('POST', self.start_url(), json={
            'access_token': self.invoice.access_token, 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual((started.status_code, self.invoice.transaction_ids.amount), (200, 115.0), started.text)

    def test_a_saved_card_is_charged_the_whole_residual(self):
        self.receipt(50.0)
        self.save_card()
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(self.attempts().amount, 115.0)
        self.assert_account(0.0, 50.0)


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditApplied(StatementCreditCase):
    """The credit a net payment left out is applied to its invoice in the ledger once the payment is recorded."""

    def open_on(self, move):
        """What is open of the receivable item of ``move``, in its currency; a credit is negative."""
        return move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').amount_residual_currency

    def assert_left(self, residual, credit):
        """The invoice is paid but for ``residual``, and the statement asks for that less the ``credit`` that is still open."""
        self.assertEqual((self.invoice.payment_state, self.invoice.amount_residual), ('partial', residual))
        self.assert_account(max(residual - credit, 0.0), credit)

    def test_every_kind_of_credit_is_applied_and_used_up(self):
        credits = self.receipt(20.0).move_id | self.customer_invoice(15.0, move_type='out_refund') | self.entry((self.customer, -10.0))
        transaction = self.charged(self.invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (70.0, 45.0))
        self.settle(transaction)
        self.assert_paid(self.invoice)
        self.assertEqual([self.open_on(move) for move in credits], [0.0, 0.0, 0.0])
        self.assertEqual(self.open_on(transaction.payment_id.move_id), 0.0)

    def gateway_of(self, branch):
        """A live Paymob gateway of ``branch``: Finance records an online payment only in the company of its invoice."""
        gateway = self.paymob.sudo().copy({'company_id': branch.id})
        gateway.write({
            **PAYMOB_CREDENTIALS, 'paymob_account_country_id': self.env.ref('base.sa').id, 'state': 'enabled', 'is_published': True,
            'journal_id': self.books[branch]['bank'].id,
        })
        lines = gateway.journal_id.inbound_payment_method_line_ids
        lines.filtered(lambda line: line.payment_provider_id == gateway).payment_account_id = self.books[branch]['asset_current']
        return gateway

    def closing_branch(self):
        """A branch on the chart of its root: stock posts nothing on an account that belongs to an archived company alone."""
        branch = self.env['res.company'].create(branch_values('Statement closing branch', self.root))
        books = self.open_books(branch, chart_of=self.root, series='48')
        receivable = self.invoice.line_ids.account_id.filtered(lambda account: account.account_type == 'asset_receivable')
        self.books = {**self.books, branch: {**books, 'asset_receivable': receivable}}
        return branch

    def net_checkout_of(self, branch):
        """An invoice of ``branch`` due before the root's, and its open checkout: 65 with the customer's credit of 50 left out."""
        invoice = self.invoice_in(branch, self.customer)
        invoice.invoice_date_due = '2026-10-29'
        started = self.start(invoice, provider_id=self.gateway_of(branch).id)
        self.assertEqual(started.status_code, 200, started.text)
        transaction = invoice.transaction_ids
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (65.0, 50.0))
        return invoice, transaction

    def test_the_credit_of_an_archived_branch_pays_an_invoice_of_the_root(self):
        branch = self.closing_branch()
        receipt = self.receipt(50.0, company=branch)
        branch.active = False
        transaction = self.charged(self.invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (65.0, 50.0))
        self.settle(transaction)
        self.assert_paid(self.invoice)
        self.assertEqual(self.open_on(receipt.move_id), 0.0)

    def test_a_credit_reserved_in_a_branch_archived_since_is_not_offered_again(self):
        branch = self.closing_branch()
        receipt = self.receipt(50.0)
        invoice, transaction = self.net_checkout_of(branch)
        branch.active = False
        self.assert_account(115.0, 50.0)
        root_payment = self.charged(self.invoice)
        self.assertEqual((root_payment.amount, root_payment.liwan_statement_credit), (115.0, 0.0))
        self.settle(root_payment)
        self.settle(transaction)
        self.assert_paid(self.invoice | invoice)
        self.assertEqual(self.open_on(receipt.move_id), 0.0)

    def test_a_payment_open_when_its_branch_is_archived_is_recorded_with_its_credit(self):
        branch = self.closing_branch()
        receipt = self.receipt(50.0, company=branch)
        invoice, transaction = self.net_checkout_of(branch)
        branch.active = False
        self.settle(transaction)
        self.assertTrue(transaction.payment_id)
        self.assert_paid(invoice)
        self.assertEqual(self.open_on(receipt.move_id), 0.0)

    def test_the_oldest_credit_is_applied_first_and_never_more_than_was_deducted(self):
        newer = self.receipt(50.0, date='2026-11-05')
        transaction = self.charged(self.invoice)
        older = self.receipt(30.0, date='2026-11-01')
        self.settle(transaction)
        self.assert_paid(self.invoice)
        self.assertEqual((self.open_on(older.move_id), self.open_on(newer.move_id)), (0.0, -30.0))

    def test_a_residual_that_grew_never_takes_more_than_was_deducted(self):
        older, newer = self.receipt(50.0, date='2026-10-30'), self.receipt(100.0)
        # As a payment that started while 90 was left of the invoice: what had settled the rest is undone since.
        transaction = self.paymob_transaction(15.0, invoice_ids=[Command.set(self.invoice.ids)])
        transaction.liwan_statement_credit = 75.0
        self.settle(transaction)
        # Matching the newer one would take 50 of it where 25 may be spent, so it stays open; the invoice is not closed either way.
        self.assertEqual((self.invoice.payment_state, self.invoice.amount_residual), ('partial', 50.0))
        self.assertEqual((self.open_on(older.move_id), self.open_on(newer.move_id)), (0.0, -100.0))

    def test_a_hook_that_clears_the_cache_as_the_credit_is_applied_loses_no_credit(self):
        """Opening the savepoint runs the pending pre-commit hooks; one that clears the cache empties a record made in memory before it."""
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        apply_credit = type(transaction)._liwan_apply_statement_credit

        def with_a_pending_hook(tx):
            tx.env.cr.precommit.add(tx.env.invalidate_all)
            return apply_credit(tx)
        with patch.object(type(transaction), '_liwan_apply_statement_credit', with_a_pending_hook):
            self.settle(transaction)
        self.assert_paid(self.invoice)

    def test_a_credit_that_was_used_meanwhile_leaves_its_part_due(self):
        receipt = self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.allocate(receipt, self.other_invoice())
        self.settle(transaction)
        self.assertEqual((self.invoice.payment_state, self.invoice.amount_residual), ('partial', 50.0))
        self.assertEqual(self.balances()['SAR'][1], 0.0)

    def test_a_credit_note_refunded_meanwhile_gives_only_what_is_left_of_it(self):
        for matched in (True, False):
            with self.subTest(matched=matched), self.env.cr.savepoint() as savepoint:
                note = self.customer_invoice(50.0, move_type='out_refund')
                transaction = self.charged(self.invoice)
                refund = self.receipt(20.0, payment_type='outbound')
                if matched:
                    (note | refund.move_id).line_ids.filtered(
                        lambda line: line.account_id.account_type == 'asset_receivable').reconcile()
                self.settle(transaction)
                # Staff left the refund unmatched: the note cannot be matched for 30 of its 50, so it waits. Due either way: 20.
                self.assert_left(*((20.0, 0.0) if matched else (50.0, 30.0)))
                if not matched:
                    self.settle(self.charged(self.invoice))
                    self.assert_paid(self.invoice)
                    self.assertEqual(self.open_on(note), -20.0, 'what was paid out')
                savepoint.rollback()
                self.env.invalidate_all()

    def test_a_receipt_rejected_meanwhile_is_not_applied(self):
        receipt = self.receipt(50.0)
        transaction = self.charged(self.invoice)
        receipt.action_reject()
        self.settle(transaction)
        self.assert_left(50.0, 0.0)

    def test_an_invoice_paid_in_full_meanwhile_takes_no_credit(self):
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.allocate(self.receipt(115.0), self.invoice)
        with self.assertNoLogs('odoo.addons.liwan_payments.models.payment_transaction', 'ERROR'):
            self.settle(transaction)
        self.assert_paid(self.invoice)
        self.assert_account(0.0, 115.0)

    def test_two_open_checkouts_never_spend_one_credit_twice(self):
        second = self.other_invoice()
        self.receipt(50.0)
        first_charge = self.charged(self.invoice)
        first_charge._set_canceled()
        second.invoice_date_due = '2026-11-01'
        second_charge = self.charged(second)
        self.assertEqual((first_charge.amount, second_charge.amount), (65.0, 65.0))
        for transaction in (second_charge, first_charge):  # the cancelled one is captured late
            transaction.state = 'pending'
            self.settle(transaction)
        self.assert_paid(second)
        self.assert_left(50.0, 0.0)

    def test_a_failed_application_keeps_the_payment_and_the_credit(self):
        receipt = self.receipt(50.0)
        transaction = self.charged(self.invoice)

        def refuse(_service, _invoice, _item):
            message = 'secret of the customer'
            raise UserError(message)
        self.patch(type(self.env['liwan.payments.service']), '_liwan_statement_match', refuse)
        with self.assertLogs('odoo.addons.liwan_payments.models.payment_transaction', 'ERROR') as logs:
            self.settle(transaction)
        self.assertIn(transaction.reference, logs.output[0])
        self.assertNotIn('secret', ''.join(logs.output))
        self.assertEqual((transaction.is_post_processed, transaction.payment_id.amount), (True, 65.0))
        self.assertEqual(self.open_on(receipt.move_id), -50.0)
        self.assert_left(50.0, 50.0)
        self.assertEqual(self.portal(f'/invoices/{self.invoice.id}').json()['status'], 'covered')

    def test_a_conflict_with_another_transaction_undoes_the_recording_for_a_retry(self):
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        transaction._set_done()
        service = type(self.env['liwan.payments.service'])

        def conflict(_service, _invoice, _item):
            raise SerializationFailure
        with patch.object(service, '_liwan_statement_match', conflict), mute_logger('odoo.addons.liwan_payments.models.payment_transaction'):
            transaction._liwan_post_process_now()
        self.assertEqual((transaction.is_post_processed, transaction.payment_id.id), (False, False))
        transaction._liwan_post_process_now()
        self.assert_paid(self.invoice)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', transaction.id)]), 1)

    def test_a_busy_ledger_record_is_a_conflict_and_a_final_refusal_is_not(self):
        """An application words the lock it could not take as its own refusal, with stock's ``LockError`` behind it."""
        for busy in (True, False):
            with self.subTest(busy=busy), self.env.cr.savepoint() as savepoint:
                self.receipt(50.0)
                transaction = self.charged(self.invoice)
                transaction._set_done()

                def refuse(_service, _invoice, _item, busy=busy):
                    code, cause = 'conflict', 'held'
                    raise LiwanAccessRule(code, 'refused', status=409) from (LockError(cause) if busy else None)
                service = type(self.env['liwan.payments.service'])
                with patch.object(service, '_liwan_statement_match', refuse), mute_logger('odoo.addons.liwan_payments.models.payment_transaction'):
                    transaction._liwan_post_process_now()
                self.assertEqual((transaction.is_post_processed, bool(transaction.payment_id)), (not busy, not busy))
                if busy:
                    transaction._liwan_post_process_now()
                    self.assert_paid(self.invoice)
                savepoint.rollback()
                self.env.invalidate_all()

    def test_a_repeated_settlement_applies_nothing_again(self):
        receipt = self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.allocate(receipt, self.other_invoice())
        self.settle(transaction)
        later = self.receipt(50.0)
        self.settle(transaction)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', transaction.id)]), 1)
        self.assertEqual((self.invoice.amount_residual, self.open_on(later.move_id)), (50.0, -50.0))

    def test_a_refused_or_cancelled_payment_applies_nothing(self):
        for end in ('_set_canceled', '_set_error'):
            with self.subTest(end=end), self.env.cr.savepoint() as savepoint:
                receipt = self.receipt(50.0)
                transaction = self.charged(self.invoice)
                getattr(transaction, end)('Refused')
                transaction._post_process()
                self.assertEqual((self.invoice.amount_residual, self.open_on(receipt.move_id)), (115.0, -50.0))
                savepoint.rollback()
                self.env.invalidate_all()

    def test_a_payment_that_did_not_start_from_the_statement_applies_nothing(self):
        receipt = self.receipt(50.0)
        transaction = self.pay_online(self.invoice, 65.0).payment_transaction_id
        self.assertEqual(transaction.liwan_statement_credit, 0.0)
        self.assertEqual(self.open_on(receipt.move_id), -50.0)
        self.assert_left(50.0, 50.0)

    def test_a_payment_from_the_statement_with_no_credit_applies_none_that_came_later(self):
        transaction = self.charged(self.invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (115.0, 0.0))
        self.receipt(50.0)
        self.settle(transaction)
        self.assert_account(0.0, 50.0)

    def test_the_credit_is_applied_after_the_link_was_revoked(self):
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.env['liwan.payments.service']._liwan_statement_revoke(self.customer, self.root)
        self.settle(transaction)
        self.assert_paid(self.invoice)

    def test_a_credit_on_another_receivable_account_stays_open(self):
        entry = self.entry((self.customer, -50.0), post=False)
        entry.line_ids.filtered('partner_id').account_id = self.env['account.account'].create({
            'name': 'Other receivable', 'code': '490900', 'account_type': 'asset_receivable', 'reconcile': True,
        })
        entry.action_post()
        self.settle(self.charged(self.invoice))
        self.assertEqual(self.open_on(entry), -50.0)
        self.assert_left(50.0, 50.0)


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditSettlement(StatementCreditCase):
    """An invoice the credit covers is closed on the word of the customer, never by opening the page."""

    def page(self, document=None):
        return self.portal(f'/invoices/{(document or self.invoice).id}').json()

    def assert_not_settleable(self, document=None):
        before = (document or self.invoice).amount_residual
        self.assertFalse(self.page(document)['settleable'])
        self.assert_error(self.settle_by_credit(document), 409, 'credit_unavailable')
        self.assertEqual((document or self.invoice).amount_residual, before)

    def test_the_customer_closes_a_covered_invoice_and_nothing_is_charged(self):
        self.receipt(150.0)
        page = self.page()
        self.assertEqual((page['status'], page['settleable']), ('covered', True))
        self.portal()
        self.assertEqual(self.invoice.amount_residual, 115.0, 'reading changes nothing')
        response = self.settle_by_credit()
        self.assertEqual((response.status_code, response.json()), (200, {'status': 'paid'}), response.text)
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        self.assert_paid(self.invoice)
        self.assert_account(0.0, 35.0)
        page = self.page()
        self.assertEqual((page['status'], page['settleable'], page['receipt']), ('paid', False, None))
        self.assertFalse(self.invoice.transaction_ids)
        self.assertEqual(self.gateway.sent, [])

    def test_a_repeated_word_changes_nothing(self):
        receipt = self.receipt(150.0)
        for _again in range(2):
            self.assertEqual(self.settle_by_credit().json(), {'status': 'paid'})
        self.assertEqual(len(receipt.move_id.line_ids.matched_debit_ids), 1)
        self.assert_account(0.0, 35.0)

    def test_the_settlement_leaves_the_part_of_an_older_invoice_alone(self):
        second = self.other_invoice()
        self.receipt(230.0)
        self.assertEqual(self.settle_by_credit(second).json(), {'status': 'paid'})
        self.assertEqual(self.balances(), {'SAR': (0.0, 115.0)})
        self.assertEqual(self.page()['status'], 'covered')

    def test_an_invoice_that_credit_notes_alone_would_close_is_left_to_staff(self):
        """Stock calls such an invoice ``reversed``: cancelled, not paid."""
        self.customer_invoice(100.0, move_type='out_refund')
        self.entry((self.customer, -15.0))
        self.assertEqual(self.page()['status'], 'covered')
        self.assert_not_settleable()

    def test_money_newer_than_a_note_that_would_close_the_invoice_goes_first(self):
        note = self.customer_invoice(115.0, move_type='out_refund')
        receipt = self.receipt(20.0, date='2027-01-15')
        self.assertTrue(self.page()['settleable'])
        self.assertEqual(self.settle_by_credit().json(), {'status': 'paid'})
        self.assert_paid(self.invoice)
        self.assertEqual((note.amount_residual, receipt.move_id.line_ids.filtered('partner_id').mapped('reconciled').count(True)), (20.0, 1))
        self.assert_account(0.0, 20.0)

    def test_a_moyasar_payment_on_its_way_is_refused_before_its_checkout_is_cancelled(self):
        self.receipt(500.0)
        transaction = self.env['payment.transaction'].create({
            'provider_id': self.moyasar.id, 'payment_method_id': self.card.id, 'reference': 'on-its-way',
            'amount': 20.0, 'currency_id': self.env.ref('base.SAR').id, 'partner_id': self.customer.id,
            'operation': 'online_redirect', 'provider_reference': 'inv-on-its-way',
            'invoice_ids': [Command.set(self.invoice.ids)],
        })
        transaction._set_pending()
        self.gateway.on('PUT', '/invoices/inv-on-its-way/cancel', lambda _path, _body: (200, {'status': 'canceled'}))
        self.assertEqual(self.page()['status'], 'processing')
        self.assert_error(self.settle_by_credit(), 409, 'credit_unavailable')
        self.assertEqual(self.gateway.sent, [])
        self.assertEqual((transaction.state, self.invoice.amount_residual), ('pending', 115.0))

    def test_an_earlier_moyasar_checkout_is_cancelled_before_the_credit_closes_the_invoice(self):
        self.gateway.on('POST', '/invoices', lambda _path, _body: (201, {'id': 'inv-early', 'url': 'https://checkout.example.test'}))
        started = self.start(provider_id=self.moyasar.id)
        self.assertEqual(started.status_code, 200, started.text)
        transaction = self.invoice.transaction_ids
        transaction._set_error('declined')
        self.env.flush_all()
        # ``create_date`` is the test transaction's start; the release compares with the wall clock.
        self.env.cr.execute('UPDATE payment_transaction SET create_date = %s WHERE id = %s', [fields.Datetime.now(), transaction.id])
        self.env.invalidate_all()
        self.receipt(115.0)
        self.gateway.sent.clear()
        self.gateway.on('PUT', '/invoices/inv-early/cancel', lambda _path, _body: (200, {'status': 'canceled'}))
        self.assertEqual(self.settle_by_credit().json(), {'status': 'paid'})
        self.assertEqual([request[:2] for request in self.gateway.sent], [('PUT', '/invoices/inv-early/cancel')])

    def test_a_credit_note_with_money_beside_it_closes_the_invoice(self):
        self.customer_invoice(100.0, move_type='out_refund')
        self.receipt(15.0)
        self.assertEqual(self.settle_by_credit().json(), {'status': 'paid'})
        self.assert_paid(self.invoice)

    def test_a_credit_note_closes_what_an_earlier_payment_left(self):
        self.pay_online(self.invoice, 65.0)
        self.customer_invoice(50.0, move_type='out_refund')
        self.assertTrue(self.page()['settleable'])
        self.assertEqual(self.settle_by_credit().json(), {'status': 'paid'})
        self.assert_paid(self.invoice)

    def test_an_invoice_the_credit_does_not_cover_is_refused(self):
        self.receipt(50.0)
        self.assert_not_settleable()

    def test_a_credit_used_after_the_page_was_read_is_refused(self):
        receipt = self.receipt(115.0)
        self.assertTrue(self.page()['settleable'])
        self.allocate(receipt, self.other_invoice())
        self.assert_not_settleable()

    def test_a_credit_on_another_account_does_not_offer_the_settlement(self):
        entry = self.entry((self.customer, -115.0), post=False)
        entry.line_ids.filtered('partner_id').account_id = self.env['account.account'].create({
            'name': 'Other receivable', 'code': '490900', 'account_type': 'asset_receivable', 'reconcile': True,
        })
        entry.action_post()
        self.assertEqual(self.page()['status'], 'covered')
        self.assert_not_settleable()

    def test_an_open_checkout_or_a_payment_on_its_way_waits(self):
        transaction = self.charged(self.invoice)
        self.receipt(300.0)
        self.assert_error(self.settle_by_credit(), 409, 'payment_in_progress')
        transaction._set_pending()
        self.assert_error(self.settle_by_credit(), 409, 'credit_unavailable')
        self.assertEqual(self.invoice.amount_residual, 115.0)

    def test_a_ledger_refusal_closes_nothing_and_tells_nothing(self):
        self.receipt(100.0)
        self.receipt(15.0)
        service = type(self.env['liwan.payments.service'])
        match = service._liwan_statement_match
        done = []

        def refuse_the_second(model, invoice, item):
            if done:
                message = 'secret of the ledger'
                raise UserError(message)
            done.append(item)
            match(model, invoice, item)
        self.patch(service, '_liwan_statement_match', refuse_the_second)
        response = self.settle_by_credit()
        self.assert_error(response, 409, 'credit_unavailable')
        self.assertNotIn('secret', response.text)
        self.env.invalidate_all()
        self.assertEqual((len(done), self.invoice.amount_residual), (1, 115.0))

    def test_only_the_token_is_accepted_and_the_gateway_budget_applies(self):
        self.receipt(150.0)
        self.assert_error(self.settle_by_credit(amount=1), 422, 'unknown_field')
        self.counted(GATEWAY_SCOPE, GATEWAY_LIMIT)
        self.assert_error(self.settle_by_credit(), 429, 'rate_limited')
        self.assertEqual(self.invoice.amount_residual, 115.0)


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditAndOrderPay(LiwanOrderCase):

    def test_an_order_asks_for_its_whole_price_whatever_the_credit(self):
        self.customer_invoice(50.0, move_type='out_refund')
        account = self.env['liwan.payments.service']._liwan_statement_account(self.statement_link()[0])
        self.assertEqual([credit for _currency, _due, credit in account.balances], [50.0])
        order = self.online_order()
        order._portal_ensure_token()
        body = self.api('GET', self.order_url(order, f'?access_token={order.access_token}')).json()
        self.assertEqual((body['amount_due'], 'credit' in body), (115.0, False))
        self.pay(order, 115.0)
        self.assertEqual(order.state, 'sale')
