# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer cheque is no credit on the statement portal until the bank collects it."""
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, ChequeCase
from .paid_event_common import PaidEventMixin


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceStatementCredit(PaidEventMixin, ChequeCase):

    def account(self):
        """``(amount due, credit)`` of the customer's statement, as the visitor who holds its link reads it."""
        self.env.flush_all()
        self.env.invalidate_all()
        service = self.env['liwan.payments.service']
        statement = service._liwan_statement_issue(self.customer, self.company)
        token = service._liwan_statement_path(statement).rpartition('=')[2]
        service = service.with_user(self.env.ref('base.public_user'))
        balances = service._liwan_statement_account(service._liwan_statement_open(statement.id, token)).balances
        return next(((due, credit) for _currency, due, credit in balances), (0.0, 0.0))

    def received(self, amount, *moves, number='S-1'):
        """A posted cheque of ``amount`` that settles ``moves``, or none."""
        values = {'invoice_ids': [move.id for move in moves]} if moves else {'partner_id': self.customer.id}
        body = self.cheque_body(amount=amount, cheque_number=number, **values)
        if moves:
            del body['partner_id'], body['payment_type']
        cheque = self.env['account.payment'].browse(self.answer('POST', CHEQUES, body, status=201)['id'])
        self.assertEqual(cheque._liwan_cheque_status(), 'in_hand')
        return cheque

    def match(self, *lines):
        self.env['account.move.line'].union(*lines).filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        ).reconcile()

    def collect(self, cheque):
        """The bank reports the money of the cheque in hand."""
        transit = cheque._seek_for_lines()[0]
        entry = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': transit.account_id.id, 'credit': transit.balance, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': transit.balance, 'name': 'bank match'}),
            ],
        })
        entry.action_post()
        (transit | entry.line_ids.filtered(lambda line: line.account_id == transit.account_id)).reconcile()
        self.assertEqual(cheque._liwan_cheque_status(), 'cleared')

    def transfer(self, amount, *moves, payment_type='inbound'):
        """A receipt of ``amount`` that is no cheque, matched with ``moves`` if any; ``outbound``: a refund paid out."""
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': payment_type, 'partner_type': 'customer', 'partner_id': self.customer.id, 'amount': amount,
            'date': DAY, 'journal_id': self.bank.id,
        })
        payment.action_post()
        if moves:
            self.match(payment.move_id.line_ids, *(move.line_ids for move in moves))
        return payment

    def order_with_a_deposit(self):
        """A sales order of 100 with its posted down payment invoice of 100."""
        order = self.env['sale.order'].with_company(self.company).create({
            'partner_id': self.customer.id,
            'order_line': [Command.create({'product_id': self.crm.id, 'product_uom_qty': 10, 'price_unit': 10, 'tax_ids': []})],
        })
        order.action_confirm()
        self.env['sale.advance.payment.inv'].with_company(self.company).with_context(
            active_model='sale.order', active_ids=order.ids, active_id=order.id,
        ).create({'advance_payment_method': 'fixed', 'fixed_amount': 100}).create_invoices()
        deposit = order.invoice_ids
        deposit.invoice_date = '2026-10-18'
        deposit.action_post()
        self.assertEqual((deposit.move_type, deposit.amount_residual), ('out_invoice', 100.0))
        return order, deposit

    def test_a_cheque_becomes_credit_when_the_bank_collects_it(self):
        self.make_move()
        cheque = self.received(50)
        self.assertEqual(self.account(), (200.0, 0.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (150.0, 50.0))

    def test_the_surplus_of_a_cheque_waits_for_its_collection_too(self):
        settled, _open = self.make_move(), self.make_move()
        cheque = self.received(250)
        self.match(settled.line_ids, cheque.move_id.line_ids)
        self.assertEqual(self.account(), (200.0, 0.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (150.0, 50.0))

    def test_a_deposited_cheque_is_not_collected_yet(self):
        self.make_move()
        cheque = self.received(50)
        batch = self.deposit({'id': cheque.id})
        self.answer('POST', f'{CHEQUES}/deposits/{batch["id"]}/validate', {})
        self.assertEqual(cheque._liwan_cheque_status(), 'deposited')
        self.assertEqual(self.account(), (200.0, 0.0))

    def test_a_bounced_cheque_is_never_credit_and_leaves_the_real_credit_alone(self):
        self.make_move()
        self.transfer(30)
        cheque = self.received(50)
        self.assertEqual(self.account(), (170.0, 30.0))
        self.return_cheque({'id': cheque.id})
        self.assertEqual(cheque._liwan_cheque_status(), 'bounced')
        self.assertEqual(self.account(), (170.0, 30.0))

    def test_a_bounced_cheque_that_settled_an_invoice_reopens_it_and_leaves_the_real_credit_alone(self):
        invoice = self.make_move()
        self.transfer(30)
        cheque = self.received(200, invoice)
        self.assertEqual(self.account(), (0.0, 30.0))
        self.return_cheque({'id': cheque.id})
        self.assertEqual(self.account(), (170.0, 30.0))

    def test_the_credit_note_of_an_invoice_a_cheque_settles_waits_for_the_cheque(self):
        self.make_move()
        settled = self.make_move()
        cheque = self.received(200, settled)
        note = self.credit_note(settled)
        self.assertEqual(note.amount_residual, 200.0)
        self.assertEqual(self.account(), (200.0, 0.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (0.0, 200.0))

    def test_the_credit_note_of_a_bounced_cheques_invoice_closes_that_invoice_only(self):
        self.make_move()
        settled = self.make_move()
        cheque = self.received(200, settled)
        self.credit_note(settled)
        self.return_cheque({'id': cheque.id})
        self.assertEqual(settled.amount_residual, 200.0)
        self.assertEqual(self.account(), (200.0, 200.0), 'the note stands against the invoice that is open again')

    def part_paid_by_cheque(self):
        """An open invoice of 1,000, and one of 1,000 a transfer of 990 and a cheque of 10 settle."""
        self.make_move(lines=[self.line(self.crm, 10)])
        settled = self.make_move(lines=[self.line(self.crm, 10)])
        self.transfer(990, settled)
        return settled, self.received(10, settled)

    def test_a_credit_note_waits_only_for_what_the_cheque_settled(self):
        settled, cheque = self.part_paid_by_cheque()
        self.credit_note(settled)
        self.assertEqual(self.account(), (10.0, 990.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (0.0, 1000.0))

    def test_a_bounce_after_the_credit_note_leaves_the_bounced_amount_due(self):
        settled, cheque = self.part_paid_by_cheque()
        self.credit_note(settled)
        self.return_cheque({'id': cheque.id})
        self.assertEqual(settled.amount_residual, 10.0)
        self.assertEqual(self.account(), (10.0, 1000.0))

    def test_two_credit_notes_of_one_invoice_wait_for_its_cheque_once(self):
        self.make_move(lines=[self.line(self.crm, 10)])
        settled = self.make_move()
        self.transfer(150, settled)
        cheque = self.received(50, settled)
        self.credit_note(settled, [self.line(price_unit=30)])
        self.assertEqual(self.account(), (1000.0, 0.0), 'at most what is open of the note')
        self.credit_note(settled, [self.line(price_unit=170)])
        self.assertEqual(self.account(), (850.0, 150.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (800.0, 200.0))

    def test_a_cheque_that_closed_a_refund_does_not_free_the_real_credit(self):
        self.make_move()
        self.transfer(100)
        refund = self.transfer(40, payment_type='outbound')
        self.assertEqual(self.account(), (140.0, 60.0))
        cheque = self.received(40)
        self.match(cheque.move_id.line_ids, refund.move_id.line_ids)
        self.assertEqual(self.account(), (140.0, 60.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (100.0, 100.0))

    def test_the_final_credit_note_of_an_order_waits_for_the_cheque_of_its_deposit(self):
        self.make_move()
        order, deposit = self.order_with_a_deposit()
        cheque = self.received(100, deposit)
        sold = order.order_line.filtered(lambda line: not line.is_downpayment and not line.display_type)
        sold.write({'product_uom_qty': 8, 'price_unit': 10})  # A new quantity alone takes the list price again.
        final = order._create_invoices(final=True)
        final.invoice_date = '2026-10-19'
        final.action_post()
        self.assertEqual((final.move_type, final.amount_residual, final.reversed_entry_id.id), ('out_refund', 20.0, False))
        self.assertEqual(self.account(), (200.0, 0.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (180.0, 20.0))
