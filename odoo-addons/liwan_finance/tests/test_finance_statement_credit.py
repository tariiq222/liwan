# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer cheque is no credit on the statement portal until the bank collects it, and none is applied before that."""
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, ChequeCase
from .paid_event_common import PaidEventMixin
from odoo.addons.liwan_payments.models.payer_service import NotSettleable
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceStatementCredit(PaidEventMixin, ChequeCase):

    def opened(self):
        """The payments service of the visitor who holds the customer's link, and the statement it opens."""
        self.env.flush_all()
        self.env.invalidate_all()
        service = self.env['liwan.payments.service']
        statement = service._liwan_statement_issue(self.customer, self.company)
        token = service._liwan_statement_path(statement).rpartition('=')[2]
        service = service.with_user(self.env.ref('base.public_user'))
        return service, service._liwan_statement_open(statement.id, token)

    def account(self):
        """``(amount due, credit)`` of the customer's statement, as the visitor who holds its link reads it."""
        service, statement = self.opened()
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

    def transfer(self, amount, *moves, payment_type='inbound', **values):
        """A receipt of ``amount`` that is no cheque, matched with ``moves`` if any; ``outbound``: a refund paid out."""
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': payment_type, 'partner_type': 'customer', 'partner_id': self.customer.id, 'amount': amount,
            'date': DAY, 'journal_id': self.bank.id, **values,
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

    # ---- the credit a net payment applies in the ledger ----

    def pay_net(self, invoice, before_recording=None):
        """Pay ``invoice`` as the statement portal charges it now, its own part of the credit deducted."""
        service = self.env['liwan.payments.service']
        account = service._liwan_statement_account(service._liwan_statement_issue(self.customer, self.company))
        provider = self.env['payment.provider'].search([('code', '=', 'paymob'), ('company_id', '=', self.company.id)])
        provider.write({**PAYMOB_CREDENTIALS, 'paymob_account_country_id': self.env.ref('base.sa').id, 'state': 'test'})
        transaction = self.env['payment.transaction'].create({
            'provider_id': provider.id, 'payment_method_id': self.env.ref('payment.payment_method_card').id,
            'currency_id': invoice.currency_id.id, 'partner_id': self.customer.id, 'reference': f'NET-{invoice.id}',
            'operation': 'online_redirect', 'amount': account.due_on(invoice), 'invoice_ids': [Command.set(invoice.ids)],
            'liwan_statement_credit': account.deducted_from(invoice),
        })
        if before_recording:
            before_recording()
        transaction._set_done()
        transaction._post_process()
        self.env.invalidate_all()
        return transaction

    def open_on(self, move):
        """What is open of the credit of ``move``."""
        return -move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').amount_residual

    def allocations(self):
        audit = self.env['liwan.finance.audit.event'].search([('action', '=', 'payment_allocated'), ('res_model', '=', 'account.payment')])
        return self.env['account.payment'].browse(audit.mapped('res_id'))

    def test_a_net_payment_applies_the_real_credit_and_leaves_an_older_cheque_alone(self):
        invoice = self.make_move()
        cheque = self.received(50)
        receipt = self.transfer(30)
        transaction = self.pay_net(invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (170.0, 30.0))
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual((self.open_on(cheque.move_id), self.open_on(receipt.move_id)), (50.0, 0.0))
        self.assertEqual(self.allocations(), receipt)

    def test_the_part_of_a_credit_note_that_waits_for_a_cheque_is_not_applied(self):
        invoice = self.make_move(lines=[self.line(self.crm, 10)])
        settled = self.make_move()
        self.transfer(150, settled)
        cheque = self.received(50, settled)
        note = self.credit_note(settled)
        self.pay_net(invoice, before_recording=lambda: self.transfer(20, payment_type='outbound'))
        self.assertEqual((invoice.payment_state, invoice.amount_residual, self.open_on(note)), ('partial', 20.0, 70.0))
        self.assertEqual(self.account(), (20.0, 0.0))
        self.collect(cheque)
        self.assertEqual(self.account(), (0.0, 50.0))

    def test_a_cheque_that_bounces_after_the_start_takes_nothing_from_the_real_credit(self):
        invoice = self.make_move()
        cheque = self.received(50)
        receipt = self.transfer(30)
        self.pay_net(invoice, before_recording=lambda: self.return_cheque({'id': cheque.id}))
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual(self.open_on(receipt.move_id), 0.0)
        self.assertEqual(self.account(), (0.0, 0.0))

    def test_a_cleared_cheque_that_bounces_no_more_is_applied(self):
        invoice = self.make_move()
        cheque = self.received(50)
        self.collect(cheque)
        self.pay_net(invoice)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual(self.open_on(cheque.move_id), 0.0)

    def test_a_net_payment_announces_the_invoice_once_with_its_net_quantities(self):
        """The credit is a note of another invoice only: the card part is money, so the invoice is paid, not reversed, and
        that note changes no quantity of it."""
        other = self.make_move(lines=[self.line(self.credit, 1)])
        self.settle(other)
        self.credit_note(other)
        known = self.events()
        invoice = self.make_move(lines=[self.line(self.crm, 5)])
        self.credit_note(invoice, [self.line(self.crm, 1)])
        transaction = self.pay_net(invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (300.0, 100.0))
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        event = self.events() - known
        self.assertEqual(len(event), 1)
        data = self.data_of(event)
        self.assertEqual((data['invoice_id'], data['lines']), (invoice.id, [{'product_code': 'APP-CRM', 'quantity': 4}]))
        transaction._post_process()
        self.assertEqual(self.events() - known, event)

    def test_a_net_payment_whose_credit_is_gone_announces_nothing(self):
        invoice = self.make_move()
        receipt = self.transfer(30)
        transaction = self.pay_net(invoice, before_recording=receipt.action_cancel)
        self.assertEqual((invoice.payment_state, invoice.amount_residual, transaction.payment_id.amount), ('partial', 30.0, 170.0))
        self.assertFalse(self.events())

    def test_a_closed_period_does_not_stop_the_credit_of_that_period(self):
        invoice = self.make_move()
        self.transfer(30)
        self.company.fiscalyear_lock_date = '2026-10-31'
        self.pay_net(invoice)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))

    def test_a_part_of_a_foreign_credit_keeps_the_rate_of_what_is_left_of_it(self):
        euro = self.env.ref('base.EUR')
        euro.active = True
        self.env['res.currency.rate'].search([('currency_id', '=', euro.id), ('company_id', '=', self.company.id)]).unlink()
        self.env['res.currency.rate'].create([
            {'currency_id': euro.id, 'company_id': self.company.id, 'name': day, 'rate': rate}
            for day, rate in (('2026-10-01', 0.25), (DAY, 0.2))
        ])
        invoice = self.make_move(currency_id=euro.id)
        receipt = self.transfer(100, currency_id=euro.id)
        self.pay_net(invoice, before_recording=lambda: self.transfer(30, payment_type='outbound', currency_id=euro.id))
        self.assertEqual((invoice.currency_id, invoice.payment_state, invoice.amount_residual), (euro, 'partial', 30.0))
        left = receipt.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertEqual((left.amount_residual_currency, left.amount_residual), (-30.0, -150.0))
        open_item = invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertEqual((open_item.amount_residual_currency, open_item.amount_residual), (30.0, 120.0))

    # ---- an invoice the credit covers, closed by the customer ----

    def settle_by_credit(self, invoice):
        """The visitor closes ``invoice`` with the credit of the customer, as the route does."""
        service, statement = self.opened()
        service.env['liwan.payments.payer']._liwan_settle(service._liwan_statement_invoice(statement, invoice.id), statement)
        self.env.invalidate_all()

    def test_the_customer_closes_a_covered_invoice_and_finance_records_it(self):
        self.transfer(150)
        note_of = self.make_move()
        self.settle(note_of)
        self.credit_note(note_of, [self.line(self.crm, 1)])
        known = self.events()
        invoice = self.make_move()
        self.settle_by_credit(invoice)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual(self.data_of(self.events() - known)['invoice_id'], invoice.id)
        self.assertEqual(self.allocations().mapped('amount'), [150.0])
        self.assertEqual(self.account(), (0.0, 50.0))
        self.settle_by_credit(invoice)
        self.assertEqual(len(self.events() - known), 1)
        self.assertEqual(self.account(), (0.0, 50.0))

    def test_an_uncollected_cheque_closes_nothing(self):
        invoice = self.make_move()
        cheque = self.received(200)
        with self.assertRaises(NotSettleable):
            self.settle_by_credit(invoice)
        self.collect(cheque)
        self.settle_by_credit(invoice)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
