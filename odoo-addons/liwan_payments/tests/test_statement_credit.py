# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer's credit on the statement: what counts, what each "pay" charges, and the paths it never touches."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LiwanOrderCase
from .test_payer import INVOICE_KEYS
from .test_refunds import LiwanRefundCase
from .test_statement import StatementBooksCase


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
        self.assertEqual((self.invoice.payment_state, self.invoice.amount_residual), ('partial', 50.0))
        self.assert_account(0.0, 50.0)
        self.assertEqual(self.rows(), {self.invoice.id: (50.0, 0.0, 'covered')})

    def test_a_settled_net_payment_is_confirmed_with_its_receipt(self):
        self.receipt(50.0)
        self.assertIsNone(self.portal(f'/invoices/{self.invoice.id}').json()['receipt'])
        transaction = self.charged(self.invoice)
        self.settle(transaction)
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['credit'], page['amount_due']), ('covered', 65.0, 50.0, 0.0))
        self.assertEqual((page['receipt']['reference'], page['receipt']['amount']), (transaction.reference, 65.0))
        # The invoice's own link still asks for the rest, so it confirms nothing.
        self.assertIsNone(self.api('GET', self.summary_url()).json()['receipt'])

    def test_a_payment_that_settles_the_invoice_no_more_shows_no_receipt_on_it(self):
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.settle(transaction)
        transaction.payment_id.move_id.line_ids.remove_move_reconcile()
        self.env.invalidate_all()
        page = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual((page['status'], page['amount_paid'], page['credit']), ('covered', 0.0, 115.0))
        self.assertIsNone(page['receipt'])

    def test_a_payment_booked_on_another_customer_shows_no_receipt(self):
        """The payer's contact moved: the ledger books the payment on another customer than the invoice it settles."""
        self.receipt(50.0)
        transaction = self.charged(self.invoice)
        self.settle(transaction)
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE account_move_line SET partner_id = %s WHERE move_id = %s',
            [self.other_customer.id, transaction.payment_id.move_id.id],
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
                self.assert_account(0.0, 50.0, link)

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
