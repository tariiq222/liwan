# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 72-hour refund clock of a failed delivery over a prepayment: what is announced as due before, between and after the
invoices that take the money, and what giving the money back does to the mark and the clock."""
from datetime import datetime, timedelta, timezone

from odoo import Command, fields
from odoo.tests import tagged

from .common import DealCase
from .finance_common import FinanceDealCase
from odoo.addons.liwan_subscriptions.tests.common import SUBSCRIPTIONS, billing_period

HOURS = 72
ALLOWED = {'allowed': True, 'reason': 'delivery_failed'}
REFUSED = {'allowed': False, 'reason': 'after_founding'}


class FailedDeliveryMoves:
    """A controlled moment for the delivery clock beside the controlled day of the deals. No team mail is sent."""
    MOMENT = datetime(2025, 3, 10, 9, 0, 0)

    def setUp(self):
        super().setUp()
        self.moment = self.MOMENT
        case = self
        subscription_model = type(self.env['liwan.subscription'])
        self.patch(subscription_model, '_liwan_now', lambda model: case.moment)
        self.patch(subscription_model, '_liwan_mail_team', lambda record, *args: None)
        # The hourly run commits its progress, which a test cursor refuses.
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    def delivery_fails(self, subscription):
        """The report that starts the clock at ``MOMENT``."""
        self.moment = self.MOMENT
        answer = subscription._liwan_apply_delivery('failed', self.MOMENT.replace(tzinfo=timezone.utc), reason='no capacity')
        self.assertTrue(answer['applied'])
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', self.MOMENT))

    def clock_at(self, subscription, hours):
        """Whether the clock of ``subscription`` makes the refund mark ``hours`` after the failure."""
        self.moment = self.MOMENT + timedelta(hours=hours)
        return subscription._liwan_settle_delivery_clock()

    def hourly_run(self, hours):
        """The hourly timers, ``hours`` after the failure."""
        self.moment = self.MOMENT + timedelta(hours=hours)
        self.env['liwan.subscription']._liwan_run_timers()
        self.env.invalidate_all()

    def announced(self, subscription):
        """How often the team was told ``(refund_due, delivery_unpaid)``."""
        Notice = self.env['liwan.subscription.notice']
        return tuple(
            Notice.search_count([('subscription_id', '=', subscription.id), ('kind', '=', kind), ('audience', '=', 'team')])
            for kind in ('refund_due', 'delivery_unpaid')
        )

    def clock_of(self, subscription):
        """``(refund_due_at, delivery_failed_at)`` as stored."""
        self.env.invalidate_all()
        return subscription.refund_due_at, subscription.delivery_failed_at

    def money_left(self, subscription):
        subscription.invalidate_recordset()
        return -sum(subscription.liwan_prepayment_line_ids.mapped('amount_residual'))


@tagged('post_install', '-at_install', 'liwan')
class TestPrepaidRefundClock(FailedDeliveryMoves, DealCase):

    MARKED = FailedDeliveryMoves.MOMENT + timedelta(hours=HOURS)

    def pay(self, order, amount):
        """A Paymob payment of ``amount`` by the customer of ``order``; the shared fixture pays as a customer of its own."""
        tx = self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)
        tx._process('paymob', self.paymob_notification(tx, round(amount * 100)))
        tx._post_process()
        return tx

    def prepaid_deal(self, payments=(300.0,)):
        """``(order, subscription)`` of a deal of 300 its customer paid by ``payments``, before its first billing day."""
        order = self.deal('percent', 50)
        for amount in payments:
            self.pay(order, amount)
        subscription = self.opened(order)
        self.assertEqual(self.money_left(subscription), sum(payments))
        return order, subscription

    def ended_and_cancelled(self, order, subscription):
        """The way out of a deal that ended free and unbilled: Sales may then give its money back."""
        subscription.with_user(self.boss)._liwan_end('the workspace could not be set up')
        self.act(self.boss, order.id, 'cancel')
        self.env.invalidate_all()

    def refund_in_sales(self, order, amount, reference):
        self.env['liwan.payments.service']._liwan_record_refund(order, amount, reference)
        self.env.invalidate_all()

    def pay_out(self, payment, amount):
        """An outbound payment of ``amount`` to the customer of ``payment``, posted by hand and allocated to nothing."""
        outbound = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': payment.partner_id.id,
            'journal_id': payment.journal_id.id, 'currency_id': payment.currency_id.id, 'amount': amount,
        })
        outbound.action_post()
        return outbound

    def give_back(self, payment, amount):
        """Pay ``amount`` of ``payment`` out and allocate it to that payment, as an accountant does."""
        (payment | self.pay_out(payment, amount))._liwan_open_receivables().reconcile()

    def half_prepaid(self):
        """``(order, subscription, invoice)`` of a deal half paid in advance, whose open first invoice took that half."""
        order, subscription = self.prepaid_deal((150.0,))
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, self.money_left(subscription)), (150.0, 0.0))
        self.assertFalse(subscription.charge_ids.settlement)
        return order, subscription, move

    def settle_by_hand(self, subscription, mode, move):
        """Staff ``activate`` or ``cover`` the subscription, from its first billing day on: the charge keeps ``move`` open."""
        self.today = max(self.today, subscription.founding_ends_on)
        charge = subscription.charge_ids[-1]
        subscription.with_user(self.boss)._liwan_manual_settle('cash', mode, charge.period_start, charge.period_end)
        self.env.invalidate_all()
        self.assertEqual((subscription.status, charge.settlement, charge.invoice_id), ('active', 'manual', move.id))
        self.assertEqual((move.state, move.amount_residual), ('posted', 150.0))

    def credited_half(self):
        """``(subscription, prepayment, receivable)`` of a half prepaid deal: the receivable is that of the posted credit note
        of its whole invoice. Posting it settled the unpaid half of the invoice, so the prepaid 150 is what is open."""
        self.today = self.START
        _order, subscription, move = self.half_prepaid()
        prepayment = self.env['account.payment'].search([('liwan_subscription_id', '=', subscription.id)])
        note = move._reverse_moves([{'date': move.date, 'invoice_date': move.invoice_date}])
        note.action_post()
        receivable = note.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertEqual((note.amount_total, receivable.amount_residual), (300.0, -150.0))
        return subscription, prepayment, receivable

    # ---- before the first invoice ----

    def test_a_deal_paid_in_full_is_due_before_its_first_invoice(self):
        _order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.assertFalse(self.clock_at(subscription, HOURS - 1))
        self.assertEqual(self.clock_of(subscription), (False, self.MOMENT))
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual(self.clock_of(subscription), (self.MARKED, self.MOMENT))
        self.assertEqual((self.announced(subscription), bool(subscription.charge_ids)), ((1, 0), False))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)

    def test_the_hourly_run_marks_it_once(self):
        _order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.hourly_run(HOURS - 1)
        self.assertEqual((self.clock_of(subscription)[0], self.announced(subscription)), (False, (0, 0)))
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription)[0], self.announced(subscription)), (self.MARKED, (1, 0)))
        self.assertEqual(subscription.log_ids.mapped('kind').count('refund_due'), 1)

    def test_a_seller_without_accounting_rights_reads_that_the_refund_is_allowed(self):
        _order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertFalse(self.env['account.payment'].with_user(self.seller).has_access('read'))
        body = self.ask(self.seller, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')
        self.assertEqual((body['refund'], bool(body['refund_due_at'])), (ALLOWED, True))

    def test_without_a_prepayment_it_is_announced_as_unpaid(self):
        subscription = self.opened(self.accepted(self.deal()))
        self.delivery_fails(subscription)
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, self.MOMENT), (0, 1)))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual(subscription._liwan_refund_allowed(), REFUSED)

    def test_a_payment_that_arrives_after_the_unpaid_notice_is_due_at_the_next_run(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        self.delivery_fails(subscription)
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription)[0], self.announced(subscription)), (False, (0, 1)))
        self.pay(order, 300.0)
        self.assertEqual(self.money_left(subscription), 300.0)
        self.hourly_run(HOURS + 1)
        self.assertEqual(
            (self.clock_of(subscription)[0], self.announced(subscription)), (self.MARKED + timedelta(hours=1), (1, 1)),
        )

    # ---- once an invoice took the money ----

    def test_a_prepayment_an_invoice_took_whole_is_judged_by_its_charge(self):
        order, subscription = self.prepaid_deal()
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.assertEqual(self.money_left(subscription), 0.0)
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual(self.announced(subscription), (1, 0))
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.assertEqual((subscription.status, self.clock_of(subscription)), ('ended', (False, False)))
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (1, 0)))

    def test_what_an_invoice_left_stays_due_after_its_charge_is_refunded(self):
        order, subscription = self.prepaid_deal()
        prepayment = subscription.liwan_prepayment_line_ids.payment_id
        move = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.assertEqual((subscription.status, self.money_left(subscription)), ('ended', 100.0))
        self.assertEqual(self.clock_of(subscription), (self.MARKED, self.MOMENT))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)
        self.give_back(prepayment, 99.99)
        self.assertAlmostEqual(self.money_left(subscription), 0.01, 2)
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)
        # What is given back outside Sales does not clear the mark; the refund itself is refused from then on.
        self.give_back(prepayment, 0.01)
        self.assertEqual((self.money_left(subscription), self.clock_of(subscription)), (0.0, (self.MARKED, self.MOMENT)))
        self.assertEqual(subscription._liwan_refund_allowed(), REFUSED)
        self.hourly_run(HOURS + 1)
        self.assertEqual(self.announced(subscription), (1, 0))

    def test_what_is_given_back_first_leaves_the_mark_to_the_charge(self):
        order, subscription = self.prepaid_deal()
        prepayment = subscription.liwan_prepayment_line_ids.payment_id
        move = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.give_back(prepayment, 100.0)
        self.assertEqual((self.money_left(subscription), self.clock_of(subscription)), (0.0, (self.MARKED, self.MOMENT)))
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.assertEqual(self.clock_of(subscription), (False, False))

    # ---- half paid in advance, on an open invoice ----

    def test_half_a_deal_on_its_open_invoice_is_due(self):
        _order, subscription, _move = self.half_prepaid()
        self.delivery_fails(subscription)
        self.assertFalse(self.clock_at(subscription, HOURS - 1))
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)

    def test_once_the_rest_is_paid_the_charge_decides(self):
        order, subscription, move = self.half_prepaid()
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.pay(order, 150.0)
        move.invalidate_recordset()
        self.assertEqual((move.amount_residual, self.money_left(subscription)), (0.0, 0.0))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual((self.clock_of(subscription)[0], subscription._liwan_refund_allowed()), (self.MARKED, ALLOWED))
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.assertEqual((self.clock_of(subscription), subscription._liwan_refund_allowed()), ((False, False), REFUSED))

    def test_a_voided_invoice_leaves_the_open_money_due(self):
        _order, subscription, move = self.half_prepaid()
        move.button_cancel()
        self.assertEqual(subscription._liwan_report_invoice_voided(move.id), 'applied')
        self.assertEqual(self.money_left(subscription), 150.0)
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual(self.announced(subscription), (1, 0))

    def test_what_a_credit_note_of_the_open_invoice_paid_out_is_not_due_again(self):
        for amount, due in ((100.0, True), (150.0, False)):
            with self.subTest(amount=amount):
                subscription, prepayment, receivable = self.credited_half()
                (receivable | self.pay_out(prepayment, amount)._liwan_open_receivables()).reconcile()
                self.assertEqual(receivable.amount_residual, amount - 150.0)
                self.delivery_fails(subscription)
                self.assertEqual(self.clock_at(subscription, HOURS), due)
                self.assertEqual(self.announced(subscription), (int(due), int(not due)))

    def test_what_a_bank_statement_line_paid_out_on_the_credit_note_is_not_due_again(self):
        """The bank line is matched straight to the credit note, so no payment exists. Of 300, only the open 150 is matched."""
        for amount, due in ((100.0, True), (150.0, False), (300.0, False)):
            with self.subTest(amount=amount):
                subscription, prepayment, receivable = self.credited_half()
                bank_line = self.env['account.bank.statement.line'].create({
                    'journal_id': prepayment.journal_id.id, 'date': receivable.date, 'payment_ref': 'given back',
                    'partner_id': receivable.partner_id.id, 'amount': -amount, 'counterpart_account_id': receivable.account_id.id,
                })
                returned = bank_line.move_id.line_ids.filtered(lambda line: line.account_id == receivable.account_id)
                self.assertEqual((returned.debit, bool(returned.payment_id)), (amount, False))
                (receivable | returned).reconcile()
                matched = min(amount, 150.0)
                partial = receivable.matched_debit_ids.filtered(lambda part: part.debit_move_id == returned)
                self.assertEqual(partial.mapped('amount'), [matched])
                self.assertEqual((receivable.amount_residual, returned.amount_residual), (matched - 150.0, amount - matched))
                self.delivery_fails(subscription)
                self.assertEqual(self.clock_at(subscription, HOURS), due)
                self.assertEqual(self.announced(subscription), (int(due), int(not due)))

    # ---- half paid in advance, settled by hand ----

    def test_half_a_deal_activated_by_hand_is_due_once(self):
        _order, subscription, move = self.half_prepaid()
        self.settle_by_hand(subscription, 'activate', move)
        self.delivery_fails(subscription)
        self.hourly_run(HOURS - 1)
        self.assertEqual((self.clock_of(subscription)[0], self.announced(subscription)), (False, (0, 0)))
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)

    def test_an_activation_by_hand_after_the_mark_keeps_the_refund_allowed(self):
        _order, subscription, move = self.half_prepaid()
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.settle_by_hand(subscription, 'activate', move)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)

    def test_the_rest_paid_after_an_activation_by_hand_leaves_it_to_the_charge(self):
        order, subscription, move = self.half_prepaid()
        self.settle_by_hand(subscription, 'activate', move)
        # The charge is settled, so its invoice takes no more of the prepayment by itself: the accountant allocates the rest.
        self.pay(order, 150.0)
        self.assertEqual(self.money_left(subscription), 150.0)
        owed = move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        (owed | subscription.liwan_prepayment_line_ids).reconcile()
        self.assertEqual((move.amount_residual, self.money_left(subscription)), (0.0, 0.0))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.assertEqual(subscription.charge_ids.settlement, 'paid')
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual((self.announced(subscription), subscription._liwan_refund_allowed()), ((1, 0), ALLOWED))
        # The refunded charge is not counted again by what its invoice took.
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        self.assertEqual((self.clock_of(subscription), subscription._liwan_refund_allowed()), ((False, False), REFUSED))

    def test_half_a_cycle_covered_by_hand_on_an_active_subscription_is_due(self):
        order, subscription = self.prepaid_deal((150.0,))
        self.today = subscription.founding_ends_on
        # The first cycle is settled without an invoice, so the money waits for the second.
        subscription.with_user(self.boss)._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
        self.today = subscription.paid_until + timedelta(days=1)
        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, self.money_left(subscription)), (150.0, 0.0))
        self.settle_by_hand(subscription, 'cover', move)
        self.assertEqual(subscription.charge_ids.mapped('settlement'), ['manual', 'manual'])
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual((self.announced(subscription), subscription._liwan_refund_allowed()), ((1, 0), ALLOWED))

    def test_an_invoice_voided_after_an_activation_by_hand_leaves_the_open_money_due(self):
        _order, subscription, move = self.half_prepaid()
        self.settle_by_hand(subscription, 'activate', move)
        move.button_cancel()
        self.assertEqual(subscription._liwan_report_invoice_voided(move.id), 'settled')
        self.assertEqual((subscription.charge_ids.invoice_id, self.money_left(subscription)), (move.id, 150.0))
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.give_back(subscription.liwan_prepayment_line_ids.payment_id, 150.0)
        self.assertEqual((self.money_left(subscription), subscription._liwan_refund_allowed()), (0.0, REFUSED))

    def test_an_invoice_number_the_prepayment_never_settled_counts_nothing(self):
        _order, subscription = self.prepaid_deal()
        self.give_back(subscription.liwan_prepayment_line_ids.payment_id, 300.0)
        self.report_created(subscription, self.subscription_invoice(self.draft_deal()))
        self.assertTrue(subscription.charge_ids.invoice_id)
        self.delivery_fails(subscription)
        self.assertFalse(self.clock_at(subscription, HOURS))
        self.assertEqual(self.announced(subscription), (0, 1))

    # ---- the subscription ended ----

    def test_an_ended_subscription_that_still_holds_the_money_is_due(self):
        order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))

    def test_money_refunded_in_sales_first_leaves_nothing_due_and_the_clock_stops(self):
        order, subscription = self.prepaid_deal((150.0, 150.0))
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        self.refund_in_sales(order, 300.0, 'GW-ALL')
        self.assertEqual((self.money_left(subscription), self.clock_of(subscription)), (0.0, (False, self.MOMENT)))
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (0, 1)))
        self.hourly_run(HOURS + 1)
        self.assertEqual(self.announced(subscription), (0, 1))

    def test_a_partial_refund_in_sales_leaves_the_rest_due_until_it_is_refunded_too(self):
        self.seats.liwan_refund_amounts = 'any'
        order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        self.refund_in_sales(order, 100.0, 'GW-PART')
        self.assertEqual(self.money_left(subscription), 200.0)
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.refund_in_sales(order, 50.0, 'GW-MORE')
        self.assertEqual((self.money_left(subscription), self.clock_of(subscription)[0]), (150.0, self.MARKED))
        self.refund_in_sales(order, 150.0, 'GW-REST')
        self.assertEqual((self.money_left(subscription), self.clock_of(subscription)), (0.0, (False, False)))
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (1, 0)))

    def test_a_refund_goes_on_the_account_of_its_payment_after_the_customers_account_changed(self):
        order, subscription = self.prepaid_deal()
        customer = order.partner_id.with_company(self.company)
        own = customer.property_account_receivable_id
        prepaid = subscription.liwan_prepayment_line_ids
        self.assertEqual((prepaid.payment_id.partner_id, prepaid.account_id), (order.partner_id, own))
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        customer.property_account_receivable_id = own.copy({'code': '199997'})
        self.refund_in_sales(order, 300.0, 'GW-MOVED')
        returned = self.env['account.payment'].search([('partner_id', '=', customer.id), ('payment_type', '=', 'outbound')])
        self.assertEqual((returned.mapped('amount'), returned.destination_account_id), ([300.0], own))
        self.assertEqual(self.money_left(subscription), 0.0)

    def test_a_refund_is_matched_with_its_own_receipt_and_leaves_the_clock_alone(self):
        self.seats.liwan_refund_amounts = 'any'
        order, subscription = self.prepaid_deal((150.0, 150.0))
        older, newer = order.transaction_ids.sorted('id')
        self.delivery_fails(subscription)
        self.ended_and_cancelled(order, subscription)
        clock = self.clock_of(subscription)
        self.refund_in_sales(order, 100.0, 'GW-PART')
        still_open = [tx.payment_id._liwan_open_receivables().mapped('amount_residual') for tx in (older, newer)]
        self.assertEqual(still_open, [[-150.0], [-50.0]])
        self.assertFalse(newer.child_transaction_ids.payment_id._liwan_open_receivables())
        self.assertEqual(self.clock_of(subscription), clock)

    def test_processing_a_refund_again_changes_nothing(self):
        self.seats.liwan_refund_amounts = 'any'
        order, subscription = self.prepaid_deal()
        self.ended_and_cancelled(order, subscription)
        self.refund_in_sales(order, 100.0, 'GW-PART')
        order.transaction_ids.child_transaction_ids._post_process()
        self.assertEqual(self.money_left(subscription), 200.0)


@tagged('post_install', '-at_install', 'liwan')
class TestRefundClockWithFinance(FailedDeliveryMoves, FinanceDealCase):

    def test_half_a_deal_on_the_bill_of_the_run_is_due_and_stays_due_once_the_rest_is_paid(self):
        order = self.seats_deal('percent', 50)
        self.pay(order, 172.5)
        subscription, bill = self.first_bill(order)
        self.assertEqual((bill.amount_residual, self.money_left(subscription)), (172.5, 0.0))
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        self.assertEqual((self.announced(subscription), subscription._liwan_refund_allowed()), ((1, 0), ALLOWED))
        self.pay(order, 172.5)
        self.env.invalidate_all()
        self.assertEqual((bill.amount_residual, subscription.charge_ids.settlement), (0.0, 'paid'))
        self.assertEqual((subscription.refund_due, subscription._liwan_refund_allowed()), (True, ALLOWED))

    def test_what_an_accountant_gives_back_by_hand_keeps_the_mark_and_refuses_a_refund(self):
        order = self.seats_deal()
        tx = self.paymob_transaction(345.0, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)
        tx._process('paymob', self.paymob_notification(tx, 34500))
        tx._post_process()
        subscription = self.opened(order)
        subscription.with_user(self.seller)._liwan_set_lines(
            [{'product_id': self.seats.id, 'quantity': 2, 'unit_price': 100.0}], 'two seats are enough',
         expected_revision=subscription.with_user(self.seller).revision, expected_lines=subscription.with_user(self.seller)._liwan_reviewed_lines(),
        )
        subscription, bill = self.first_bill(order)
        self.assertEqual((bill.amount_total, bill.amount_residual, self.money_left(subscription)), (230.0, 0.0, 115.0))
        self.delivery_fails(subscription)
        self.assertTrue(self.clock_at(subscription, HOURS))
        # What the Finance bridge reports once the credit note of the bill was paid out in money.
        self.assertEqual(subscription._liwan_report_invoice_refunded(bill.id), 'applied')
        self.assertEqual((subscription.status, subscription.refund_due), ('ended', True))

        prepayment = tx.payment_id
        returned = self.ask(self.accountant, 'POST', '/api/v1/finance/payments/standalone', {
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': order.partner_id.id, 'amount': 115.0,
            'payment_date': fields.Date.to_string(fields.Date.today()), 'journal_id': prepayment.journal_id.id,
        }, expect=201)
        self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)
        self.ask(self.accountant, 'POST', f'/api/v1/finance/payments/{prepayment.id}/allocate', {'payment_ids': [returned['id']]})
        self.env.invalidate_all()
        self.assertEqual((self.money_left(subscription), subscription.refund_due), (0.0, True))
        self.assertEqual(subscription._liwan_refund_allowed(), REFUSED)
