# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer cheque is no credit on the statement portal until the bank collects it."""
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, ChequeCase
from .paid_event_common import PaidEventMixin


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceStatementCredit(PaidEventMixin, ChequeCase):

    def account(self):
        """``(amount due, credit)`` of the customer's statement."""
        self.env.flush_all()
        self.env.invalidate_all()
        service = self.env['liwan.payments.service']
        statement = service._liwan_statement_issue(self.customer, self.company)
        balances = service._liwan_statement_account(statement).balances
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

    def transfer(self, amount):
        """A receipt of ``amount`` that is no cheque: real credit."""
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.customer.id, 'amount': amount,
            'date': DAY, 'journal_id': self.bank.id,
        })
        payment.action_post()
        return payment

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
