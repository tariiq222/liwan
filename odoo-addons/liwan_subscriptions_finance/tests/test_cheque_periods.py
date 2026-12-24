# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A cheque delays the payment of a period and gives none away: a period served while a cheque was waited for is billed as itself.

Day 0 is 10 March 2025 and the cycle is monthly: the periods are days 0 to 30, 31 to 60, 61 to 91 and 92 to 121.
"""
from odoo.tests import tagged

from .test_cheque_pause import PauseCase

FIRST, SECOND, THIRD, FOURTH = (0, 30), (31, 60), (61, 91), (92, 121)


class PeriodCase(PauseCase):

    def offset(self, day):
        return (day - self.START).days

    def billed_periods(self, subscription):
        """The periods billed so far in order, as days, each checked to have one invoice of its own."""
        charges = subscription.charge_ids.sorted('sequence')
        invoices = self.invoices_of(subscription)
        self.assertEqual(sorted(charges.mapped('invoice_id')), invoices.ids)
        self.assertEqual(len(set(invoices.mapped('invoice_origin'))), len(invoices))
        return [(self.offset(charge.period_start), self.offset(charge.period_end)) for charge in charges]

    def open_invoice(self, subscription):
        """The invoice of the one unpaid period."""
        return self.env['account.move'].browse(subscription._liwan_unsettled_charge().invoice_id)

    def assert_paid_until(self, subscription, offset):
        self.assertEqual((subscription.status, self.offset(subscription.paid_until)), ('active', offset))

    def assert_owes(self, subscription, period, grace_ends):
        """The one unpaid period is ``period``, with its grace running until day ``grace_ends``."""
        self.assertEqual(self.billed_periods(subscription)[-1], period)
        self.assertTrue(self.open_invoice(subscription))
        self.assertEqual(self.offset(subscription.grace_ends_on), grace_ends)

    def pay_on(self, subscription, offset):
        """The open invoice is paid by card on day ``offset``, before the jobs of that day."""
        self.today = self.on_day(offset)
        self.register_payment(self.open_invoice(subscription))

    def collect_on(self, cheque, offset):
        self.today = self.on_day(offset)
        self.collect(cheque)

    def held_until(self, dated, arrives=2):
        """A subscription whose first invoice waits for a cheque dated day ``dated``."""
        subscription, invoice = self.overdue(arrives)
        cheque = self.cheque_of(invoice, dated=dated)
        self.go_to(dated)
        self.assertEqual(self.billed_periods(subscription), [FIRST])
        return subscription, cheque


@tagged('post_install', '-at_install', 'liwan')
class TestPeriodsServedOnACheque(PeriodCase):

    def test_a_cheque_of_45_days_pays_its_own_period_and_the_next_is_invoiced(self):
        subscription, cheque = self.held_until(45)
        self.collect_on(cheque, 45)
        self.assert_paid_until(subscription, 30)
        self.assertFalse(subscription.anchor_date)
        self.go_to(45)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND])
        self.assert_owes(subscription, SECOND, 51)
        self.assertEqual(self.told(subscription, 'payment_overdue')[-1], 51)

    def test_a_cheque_collected_the_day_after_the_period_loses_no_month(self):
        for dated in (29, 30, 31):
            with self.subTest(dated=dated):
                self.today = self.START
                subscription, cheque = self.held_until(dated)
                self.go_to(31)
                self.collect_on(cheque, 31)
                self.assert_paid_until(subscription, 30)
                self.go_to(31)
                self.assert_owes(subscription, SECOND, 37)

    def test_a_bounce_after_the_period_and_a_card_within_the_grace_pay_the_served_period(self):
        subscription, cheque = self.held_until(35)
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.go_to(35)
        self.assert_owes(subscription, FIRST, 39)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 39])
        self.pay_on(subscription, 37)
        self.assert_paid_until(subscription, 30)
        self.go_to(37)
        self.assert_owes(subscription, SECOND, 43)

    def test_a_bounce_after_the_period_then_a_suspension_and_a_payment_pay_every_served_period(self):
        subscription, cheque = self.held_until(35)
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.go_to(35)
        self.go_to(40)
        self.assertEqual(subscription.status, 'suspended')
        self.pay_on(subscription, 50)
        self.assert_paid_until(subscription, 30)
        self.go_to(50)
        self.assert_owes(subscription, SECOND, 56)
        self.pay_on(subscription, 52)
        self.assert_paid_until(subscription, 60)

    def test_periods_paid_by_postdated_cheques_one_after_the_other_have_one_invoice_each(self):
        subscription, _invoice = self.overdue(2)
        for period, dated in ((FIRST, 45), (SECOND, 75), (THIRD, 105)):
            self.assert_owes(subscription, period, self.offset(subscription.grace_ends_on))
            cheque = self.cheque_of(self.open_invoice(subscription), dated=dated)
            self.go_to(dated)
            self.collect_on(cheque, dated)
            self.assert_paid_until(subscription, period[1])
            if period != THIRD:
                self.go_to(dated)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD])
        self.assertEqual(subscription.charge_ids.mapped('settlement'), ['paid'] * 3)
        self.go_to(105)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD, FOURTH])

    def test_the_periods_that_fell_due_during_a_cheque_of_90_days_are_billed_as_themselves(self):
        subscription, cheque = self.held_until(90)
        self.collect_on(cheque, 90)
        self.go_to(90)
        self.assert_owes(subscription, SECOND, 96)
        self.pay_on(subscription, 95)
        self.assert_paid_until(subscription, 60)
        self.go_to(95)
        self.assert_owes(subscription, THIRD, 101)
        late = self.cheque_of(self.open_invoice(subscription), dated=110)
        self.go_to(110)
        self.collect_on(late, 110)
        self.assert_paid_until(subscription, 91)
        self.go_to(110)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD, FOURTH])

    def test_a_suspension_for_one_of_those_periods_changes_nothing_about_them(self):
        subscription, cheque = self.held_until(90)
        self.collect_on(cheque, 90)
        self.go_to(90)
        self.go_to(97)
        self.assertEqual(subscription.status, 'suspended')
        self.pay_on(subscription, 110)
        self.assert_paid_until(subscription, 60)
        self.go_to(110)
        self.assert_owes(subscription, THIRD, 116)
        self.go_to(117)
        self.assertEqual(subscription.status, 'suspended')
        self.pay_on(subscription, 125)
        self.assert_paid_until(subscription, 91)
        self.go_to(125)
        self.assert_owes(subscription, FOURTH, 131)
        # The fourth period began after the wait and was not served to its end: a late payment pays from its own day.
        self.pay_on(subscription, 130)
        self.assertEqual((subscription.status, subscription.anchor_date), ('active', self.today))

    def test_a_period_that_was_running_when_the_cheque_was_collected_is_billed_as_itself_when_it_is_paid_late(self):
        subscription, cheque = self.held_until(45)
        self.collect_on(cheque, 45)
        self.go_to(45)
        self.go_to(52)
        self.assertEqual(subscription.status, 'suspended')
        self.pay_on(subscription, 70)
        self.assert_paid_until(subscription, 60)
        self.go_to(70)
        self.assert_owes(subscription, THIRD, 76)

    def test_the_arrears_of_a_long_wait_are_caught_up_without_a_gap(self):
        """The third period fell due after the wait but before the second one was paid, and the service never stopped."""
        subscription, cheque = self.held_until(45)
        self.settings.grace_days = 30
        self.collect_on(cheque, 45)
        self.go_to(45)
        self.pay_on(subscription, 70)
        self.assert_paid_until(subscription, 60)
        self.go_to(70)
        self.assert_owes(subscription, THIRD, 99)
        self.pay_on(subscription, 95)
        self.assert_paid_until(subscription, 91)
        self.assertEqual(self.billed_periods(subscription), [FIRST, SECOND, THIRD])

    def test_a_seller_covering_the_held_period_by_hand_covers_that_period(self):
        subscription, cheque = self.held_until(45)
        self.unallocate(cheque)
        subscription.with_user(self.manager)._liwan_manual_settle('agreed', 'activate')
        self.env.invalidate_all()
        self.assert_paid_until(subscription, 30)


@tagged('post_install', '-at_install', 'liwan')
class TestLatePaymentsAsBefore(PeriodCase):

    def assert_restarts(self, subscription):
        """The paid period starts today."""
        self.assertEqual((subscription.status, subscription.anchor_date), ('active', self.today))
        self.assertGreater(subscription.paid_until, self.today)

    def test_a_late_payer_without_a_cheque_restarts_from_the_payment(self):
        for paid in (10, 34):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, _invoice = self.overdue(0)
                self.go_to(7)
                self.assertEqual(subscription.status, 'suspended')
                self.go_to(paid - 1)
                self.pay_on(subscription, paid)
                self.assert_restarts(subscription)

    def test_a_cheque_that_bounced_well_inside_the_period_then_a_late_payment_restarts(self):
        for paid in (25, 40):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, invoice = self.overdue(4)
                cheque = self.cheque_of(invoice, dated=25)
                self.go_to(14)
                self.bounce_today(cheque)
                self.go_to(14)
                self.go_to(17)
                self.assertEqual(subscription.status, 'suspended')
                self.pay_on(subscription, paid)
                self.assert_restarts(subscription)

    def test_a_cheque_received_after_the_suspension_restarts_from_the_collection(self):
        subscription, invoice = self.overdue(0)
        self.go_to(7)
        self.go_to(10)
        cheque = self.cheque_of(invoice, dated=40)
        self.go_to(40)
        self.collect_on(cheque, 40)
        self.assert_restarts(subscription)

    def bounce_today(self, cheque):
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.env.invalidate_all()
