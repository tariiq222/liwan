# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Independent cases of the pause of the clocks while a cheque is under collection, with dates derived by hand from the rule:
the last day of a clock is the date of the cheque plus the days that were left (today included) when the pause began.

Day 0 is the billing day, 10 March 2025; with seven grace days the last day to pay is day 6, and a suspension that starts
on day 7 ends on day 36. Days 4 and 5 are a Friday and a Saturday.
"""
from datetime import date

from odoo.tests import tagged

from . import test_cheque_race
from .test_cheque_pause import PauseCase
from .test_cheque_periods import FIRST, PeriodCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_subscriptions.tests.common import billing_period

SUSPENDED_END = 36


class IndependentPauseCase(PauseCase):

    def suspended(self):
        """A subscription suspended on day 7 until day 36, and its invoice."""
        subscription, invoice = self.overdue(0)
        self.go_to(7)
        self.assert_suspension_ends(subscription, SUSPENDED_END)
        return subscription, invoice

    def assert_suspension_ends(self, subscription, offset):
        self.assertEqual((subscription.status, subscription.suspension_ends_on), ('suspended', self.on_day(offset)))

    def walk(self, first, last):
        """Both jobs on every day from ``first`` to ``last``."""
        for offset in range(first, last + 1):
            self.go_to(offset)

    def bounce_on(self, cheque, offset, typed=None):
        """On day ``offset`` a person records that ``cheque`` bounced, typing day ``typed`` (that day by default)."""
        self.today = self.on_day(offset)
        cheque._liwan_bounce_cheque(self.on_day(offset if typed is None else typed), 'Returned')
        self.env.invalidate_all()

    def assert_renewal_runs_on_time(self, subscription):
        self.assertEqual(subscription.status, 'active')
        renewal = (subscription.renewal_date - self.START).days
        self.go_to(renewal)
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('active', self.on_day(renewal + 6)))
        self.assertEqual(self.told(subscription, 'payment_overdue')[-1], renewal + 6)
        self.go_to(renewal + 7)
        self.assertEqual(subscription.status, 'suspended')

    def footprint(self, subscription):
        """Everything a clock could write."""
        self.env.invalidate_all()
        return (
            subscription.status, subscription.grace_ends_on, subscription.suspension_ends_on, subscription.revision,
            subscription.charge_ids.liwan_clock_resumes_on, len(subscription.log_ids),
            self.env['liwan.subscription.notice'].search_count([('subscription_id', '=', subscription.id)]),
        )


@tagged('post_install', '-at_install', 'liwan')
class TestIndependentGracePause(IndependentPauseCase):

    def test_the_arithmetic_across_a_bounce_and_a_second_cheque_after_it(self):
        subscription, invoice = self.overdue(2)
        first = self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 25)
        self.go_to(8)
        self.bounce_on(first, 9)
        self.go_to(9)
        # Five days were left on day 2: days 9 to 13.
        self.assert_grace_ends(subscription, 13)
        self.go_to(11)
        self.cheque_of(invoice, dated=30)
        # Three days were left on day 11.
        self.assert_grace_ends(subscription, 33)
        self.walk(12, 30)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 13])
        self.walk(31, 33)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 13, 33])
        self.assert_grace_ends(subscription, 33)
        self.go_to(34)
        self.assertEqual(subscription.status, 'suspended')

    def test_a_date_on_a_weekend_passes_the_same_with_a_run_each_day_or_none(self):
        """Recorded on day 2 with five days left and dated Friday (day 4): the last day is day 9."""
        for days in ((3, 4, 5, 6, 7, 8, 9), (5, 9), (9,)):
            with self.subTest(days=days):
                self.today = self.START
                subscription, invoice = self.overdue(2)
                self.cheque_of(invoice, dated=4)
                for offset in days:
                    self.go_to(offset)
                    self.assert_grace_ends(subscription, 9)
                    told = [6] if offset < 5 else [6, 9]
                    self.assertEqual(self.told(subscription, 'payment_overdue'), told)
                self.go_to(10)
                self.assertEqual(subscription.status, 'suspended')

    def test_a_weekend_and_more_without_any_run_suspends_at_the_first_run_after_the_last_day(self):
        subscription, invoice = self.overdue(2)
        self.cheque_of(invoice, dated=4)
        self.go_to(10)
        self.assert_suspension_ends(subscription, 39)

    def test_the_job_run_again_and_again_writes_nothing_new(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=12)
        for offset in (4, 8, 12, 13, 15):
            self.go_to(offset)
            before = self.footprint(subscription)
            self.go_to(offset)
            self.env['liwan.subscription'].browse(subscription.id)._liwan_refresh_clock()
            self.assertEqual(self.footprint(subscription), before)
        self.assert_grace_ends(subscription, 15)

    def test_a_first_cheque_past_its_date_lets_the_clock_run_whatever_the_second_says(self):
        subscription, invoice = self.overdue(2)
        self.cheque_of(invoice, dated=3, amount=300.0)
        self.go_to(4)
        self.cheque_of(invoice, dated=30)
        self.go_to(4)
        self.assert_suspended_after(subscription, 6)

    def test_two_cheques_completed_on_the_date_of_the_first_pause_until_that_date(self):
        subscription, invoice = self.overdue(2)
        self.cheque_of(invoice, dated=4, amount=300.0)
        self.go_to(4)
        self.assert_grace_ends(subscription, 6)
        self.cheque_of(invoice, dated=30)
        self.assert_grace_ends(subscription, 7)
        self.go_to(5)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 7])
        self.assert_suspended_after(subscription, 7)

    def test_a_bounce_of_one_of_two_cheques_and_a_new_one_for_its_share(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=20, amount=300.0)
        second = self.cheque_of(invoice, dated=30)
        self.assert_grace_ends(subscription, 23)
        self.bounce_on(second, 10)
        self.go_to(10)
        self.assertEqual(invoice.payment_state, 'partial')
        self.assert_grace_ends(subscription, 12)
        self.go_to(11)
        self.cheque_of(invoice, dated=25)
        # Two days were left on day 11 and the first cheque, dated day 20, is the earliest.
        self.assert_grace_ends(subscription, 22)
        self.assert_suspended_after(subscription, 22)

    def test_a_replacement_dated_earlier_brings_the_date_back_without_a_run_between(self):
        subscription, invoice = self.overdue(4)
        first = self.cheque_of(invoice, dated=30)
        self.go_to(9)
        self.cancel(first)
        self.cheque_of(invoice, dated=15)
        self.go_to(9)
        self.assert_grace_ends(subscription, 18)
        self.assert_suspended_after(subscription, 18)

    def test_a_cheque_replaced_after_its_date_keeps_the_days_the_clock_ran(self):
        for run_between in (False, True):
            with self.subTest(run_between=run_between):
                self.today = self.START
                subscription, invoice = self.overdue(2)
                first = self.cheque_of(invoice, dated=8)
                self.walk(3, 11)
                self.assert_grace_ends(subscription, 13)
                self.bounce_on(first, 12, typed=3)
                if run_between:
                    self.go_to(12)
                    self.assert_grace_ends(subscription, 13)
                self.cheque_of(invoice, dated=20)
                self.assert_grace_ends(subscription, 22)
                self.assert_suspended_after(subscription, 22)

    def test_a_cheque_on_the_day_after_the_last_day_is_not_suspended_until_after_its_date(self):
        subscription, invoice = self.overdue(6)
        self.today = self.on_day(7)
        self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 20)
        self.assert_suspended_after(subscription, 20)

    def test_a_cheque_when_the_days_ran_out_unsuspended_has_no_day_left_to_add(self):
        """No run since day 6; on day 9 nothing is left of the grace, so the last day is the date of the cheque."""
        subscription, invoice = self.overdue(6)
        self.today = self.on_day(9)
        self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 20)

    def test_a_cheque_when_the_days_ran_out_unsuspended_still_waits_for_its_date(self):
        subscription, invoice = self.overdue(6)
        self.today = self.on_day(9)
        self.cheque_of(invoice, dated=20)
        self.go_to(20)
        self.assertEqual((subscription.status, self.told(subscription, 'payment_overdue')), ('founding', [6]))
        self.go_to(21)
        self.assertEqual(subscription.status, 'suspended')

    def test_a_cheque_on_the_billing_day_before_the_clock_started_that_bounces(self):
        subscription, invoice = self.billed()
        cheque = self.cheque_of(invoice, dated=10)
        self.assert_grace_ends(subscription, 17)
        self.bounce_on(cheque, 5)
        self.go_to(5)
        self.assert_grace_ends(subscription, 11)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [11])
        self.assert_suspended_after(subscription, 11)

    def billed_in_advance(self):
        """A subscription whose first billing day is day 5, its invoice already posted and reported, today being day 0."""
        subscription = self.make(founding_in=5)
        self.today = self.on_day(5)
        due = subscription._liwan_due_charge(self.today)
        journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')], limit=1)
        move = self.env['account.move'].create(self.env['account.move']._liwan_subscription_values(due, journal))
        move.action_post()
        self.today = self.START
        self.env.invalidate_all()
        return subscription, move

    def test_a_cheque_bouncing_before_the_renewal_date_leaves_the_grace_alone(self):
        subscription, invoice = self.billed_in_advance()
        cheque = self.cheque_of(invoice, dated=20)
        self.bounce_on(cheque, 3)
        self.go_to(3)
        self.assertFalse(subscription.grace_ends_on)
        self.go_to(5)
        self.assert_grace_ends(subscription, 11)
        self.assert_suspended_after(subscription, 11)

    def test_a_cheque_bouncing_after_the_renewal_date_leaves_the_whole_grace_from_that_day(self):
        subscription, invoice = self.billed_in_advance()
        cheque = self.cheque_of(invoice, dated=20)
        self.walk(1, 7)
        self.assert_grace_ends(subscription, 27)
        self.bounce_on(cheque, 8)
        self.go_to(8)
        self.assert_grace_ends(subscription, 14)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [14])
        self.assert_suspended_after(subscription, 14)

    def test_an_invoice_reset_during_the_pause_and_posted_again_waits_for_the_cheque_still_on_it(self):
        """Stock keeps the cheque allocated through the reset; the new grace of seven days starts after its date."""
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.go_to(8)
        invoice.button_draft()
        self.env.invalidate_all()
        self.assertFalse(subscription.grace_ends_on)
        invoice.action_post()
        self.env.invalidate_all()
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.go_to(8)
        self.assert_grace_ends(subscription, 32)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6])
        self.assert_suspended_after(subscription, 32)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 32])

    def test_the_end_of_a_subscription_during_the_pause_sends_no_payment_notice_and_the_money_settles_the_period(self):
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=25)
        self.go_to(10)
        subscription.with_user(self.manager)._liwan_end('the customer left')
        self.env.invalidate_all()
        before = self.footprint(subscription)
        for offset in (10, 26, 40):
            self.go_to(offset)
            self.assertEqual(self.footprint(subscription), before)
        self.assertEqual(self.told(subscription, 'payment_overdue', 'suspended', 'suspension_ending'), [6])
        self.collect(cheque)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('ended', 'paid'))
        self.assertFalse(subscription.charge_ids.paid_on_ended or subscription.refund_due_at)

    def test_the_renewal_after_a_collection_during_the_pause_inherits_nothing(self):
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=60)
        self.go_to(8)
        self.collect(cheque)
        self.assert_renewal_runs_on_time(subscription)

    def test_a_read_only_tenant_is_written_nothing_past_the_date_and_keeps_the_counted_pause(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=10)
        before = self.footprint(subscription)
        profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        for offset in (5, 11, 12):
            self.go_to(offset)
            self.assertEqual(self.footprint(subscription), before)
        profile.write({'status': 'active'})
        self.go_to(12)
        self.assert_grace_ends(subscription, 13)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 13])


@tagged('post_install', '-at_install', 'liwan')
class TestIndependentSuspensionPause(IndependentPauseCase):

    def test_the_notices_of_a_pause_taken_three_days_before_the_end(self):
        subscription, invoice = self.suspended()
        self.walk(8, 34)
        self.assertEqual(self.told(subscription, 'suspension_ending'), [36])
        cheque = self.cheque_of(invoice, dated=40)
        # Three days were left on day 34.
        self.assert_suspension_ends(subscription, 43)
        self.walk(34, 40)
        self.assertEqual(self.told(subscription, 'suspended', 'suspension_ending', 'ended'), [36, 36])
        self.go_to(41)
        self.go_to(41)
        self.assertEqual(self.told(subscription, 'suspended', 'suspension_ending', 'ended'), [36, 36, 43, 43])
        self.walk(42, 43)
        self.assert_suspension_ends(subscription, 43)
        self.go_to(44)
        # The days are over, the cheque is still at the bank: the end waits until it is gone.
        self.assert_suspension_ends(subscription, 43)
        self.bounce_on(cheque, 46)
        self.go_to(46)
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual(self.told(subscription, 'suspended'), [36, 43])
        self.assertEqual(self.told(subscription, 'suspension_ending'), [36, 43, 43])
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6])

    def test_a_bounce_typed_in_the_past_gives_back_only_the_days_that_did_not_pass(self):
        subscription, invoice = self.suspended()
        self.go_to(12)
        cheque = self.cheque_of(invoice, dated=50)
        self.assert_suspension_ends(subscription, 75)
        self.walk(13, 19)
        self.bounce_on(cheque, 20, typed=12)
        self.go_to(20)
        self.go_to(20)
        # Twenty five days were left on day 12: days 20 to 44.
        self.assert_suspension_ends(subscription, 44)
        self.assertEqual(self.told(subscription, 'suspended'), [36, 44])
        self.go_to(44)
        self.assert_suspension_ends(subscription, 44)
        self.go_to(45)
        self.assertEqual(subscription.status, 'ended')

    def test_a_reset_of_the_invoice_during_the_pause_lets_the_suspension_run_on(self):
        subscription, invoice = self.suspended()
        self.go_to(10)
        self.cheque_of(invoice, dated=40)
        self.assert_suspension_ends(subscription, 67)
        self.go_to(15)
        invoice.button_draft()
        self.env.invalidate_all()
        self.go_to(15)
        # Twenty seven days were left on day 10: days 15 to 41.
        self.assert_suspension_ends(subscription, 41)

    def test_a_part_by_transfer_and_a_short_cheque_leave_the_end_where_it_was(self):
        subscription, invoice = self.suspended()
        self.go_to(10)
        self.register_payment(invoice, amount=100.0)
        self.cheque_of(invoice, dated=40, amount=200.0)
        self.go_to(10)
        self.assert_suspension_ends(subscription, SUSPENDED_END)
        self.assertFalse(subscription.charge_ids.liwan_clock_resumes_on)

    def test_the_renewal_after_a_collection_out_of_suspension_inherits_nothing(self):
        subscription, invoice = self.suspended()
        self.go_to(10)
        cheque = self.cheque_of(invoice, dated=40)
        self.go_to(12)
        self.collect(cheque)
        self.assert_renewal_runs_on_time(subscription)

    def test_a_cheque_when_the_suspension_ran_out_unended_has_no_day_left_to_add(self):
        """No run since day 7; on day 40 nothing is left of the suspension, so the last day is the date of the cheque."""
        subscription, invoice = self.suspended()
        self.today = self.on_day(40)
        self.cheque_of(invoice, dated=50)
        self.assert_suspension_ends(subscription, 50)


@tagged('post_install', '-at_install', 'liwan')
class TestIndependentChequeRaces(test_cheque_race.TestChequeRaces):
    """On 18 October the grace ends on the 20th; the card's half is allocated, the cheque of the 19th is waited for (last
    day 22), then the card's half is taken back. On the 19th three days are left again."""

    def card_taken_back(self, fixture):
        self.commit_step(self.match(fixture['card_match']))
        self.assertEqual(self.clock(), ('founding', self.clock_day.replace(day=22)))

        def unallocate_card(env):
            lines = env['account.move.line'].browse(fixture['card_match'])
            lines.filtered(lambda line: line.move_id.id != self.invoice_id).remove_move_reconcile()

        self.commit_step(unallocate_card)
        self.clock_day = self.clock_day.replace(day=19)
        return unallocate_card

    def test_the_card_allocated_again_while_the_run_takes_the_days_back(self):
        with self.overdue(grace_ends_on=date(2026, 10, 20)) as fixture:
            self.card_taken_back(fixture)
            self.race(self.run_clock, self.match(fixture['card_match']))
            self.commit_step(self.run_clock)
            self.assertEqual(self.clock(), ('founding', date(2026, 10, 22)))

    def test_the_run_while_the_card_is_allocated_again(self):
        with self.overdue(grace_ends_on=date(2026, 10, 20)) as fixture:
            self.card_taken_back(fixture)
            self.race(self.match(fixture['card_match']), self.run_clock)
            self.commit_step(self.run_clock)
            self.assertEqual(self.clock(), ('founding', date(2026, 10, 22)))

    def test_the_run_on_a_snapshot_from_before_the_allocation_was_undone(self):
        with self.overdue(grace_ends_on=date(2026, 10, 20)) as fixture:
            unallocate_card = self.card_taken_back(fixture)
            self.clock_day = self.clock_day.replace(day=18)
            self.commit_step(self.match(fixture['card_match']))
            self.clock_day = self.clock_day.replace(day=19)
            with self.registry.cursor() as stale:
                self.assertEqual(self.subscription(self._env(stale)).status, 'founding')  # opens the snapshot
                self.commit_step(unallocate_card)
                self.run_clock(self._env(stale))
                stale.commit()
            self.commit_step(self.run_clock)
            self.commit_step(self.run_clock)
            self.assertEqual(self.clock(), ('founding', date(2026, 10, 21)))


@tagged('post_install', '-at_install', 'liwan')
class TestIndependentBilledPeriod(PeriodCase):
    """The table "What a cheque does to the billed period". The first period is days 0 to 30."""

    def go_through(self, *offsets):
        for offset in offsets:
            self.go_to(offset)

    def settlements(self, subscription):
        return subscription.charge_ids.sorted('sequence').mapped('settlement')

    def test_three_periods_with_cheques_dated_long_after_them_have_one_invoice_each(self):
        subscription, _invoice = self.overdue(2)
        first = self.cheque_of(self.open_invoice(subscription), dated=45)
        self.assert_grace_ends(subscription, 35)
        self.go_through(31, 36)
        self.assert_suspension_ends(subscription, 75)
        # Suspended and touched, paid after day 30: the next period starts on the payment day.
        self.collect_on(first, 45)
        self.go_to(45)
        self.assert_owes(subscription, (45, 74), 51)
        self.assertEqual(self.offset(subscription.renewal_date), 45)
        self.go_to(47)
        second = self.cheque_of(self.open_invoice(subscription), dated=137)
        self.assertEqual(self.offset(subscription.grace_ends_on), 79)
        self.go_to(60)
        self.collect_on(second, 60)
        self.assert_paid_until(subscription, 74)
        self.assertEqual(self.offset(subscription.renewal_date), 75)
        self.go_to(75)
        self.assert_owes(subscription, (75, 105), 81)
        self.go_to(76)
        third = self.cheque_of(self.open_invoice(subscription), dated=200)
        self.assertEqual(self.offset(subscription.grace_ends_on), 111)
        self.go_through(106, 112)
        self.assert_suspension_ends(subscription, 230)
        self.go_to(150)
        self.collect_on(third, 150)
        self.go_through(150, 150)
        self.assertEqual(self.billed_periods(subscription), [FIRST, (45, 74), (75, 105), (150, 180)])
        self.assertEqual(self.settlements(subscription), ['paid', 'paid', 'paid', False])

    def test_cheques_replaced_in_a_row_never_carry_the_grace_past_the_period(self):
        subscription, _invoice = self.overdue(2)
        cheque = self.cheque_of(self.open_invoice(subscription), dated=45)
        for day, dated, undo in ((20, 90, self.cancel), (29, 50, self.bounce_today), (32, 60, self.unallocate)):
            self.go_to(day)
            undo(cheque)
            cheque = self.cheque_of(self.open_invoice(subscription), dated=dated)
            self.go_to(day)
            self.assert_grace_ends(subscription, 35)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [6, 35])
        self.assert_suspended_after(subscription, 35)
        # Thirty days from day 36, waiting until day 60.
        self.assert_suspension_ends(subscription, 90)
        self.assertEqual(self.billed_periods(subscription), [FIRST])

    def test_a_replacement_dated_within_the_period_leaves_the_cap_behind(self):
        subscription, _invoice = self.overdue(2)
        cheque = self.cheque_of(self.open_invoice(subscription), dated=90)
        self.go_to(10)
        self.cancel(cheque)
        self.cheque_of(self.open_invoice(subscription), dated=15)
        self.go_to(10)
        self.assert_grace_ends(subscription, 20)
        self.assert_suspended_after(subscription, 20)

    def test_a_cheque_dated_on_or_one_day_after_the_last_day_of_the_period(self):
        for dated in (30, 31):
            with self.subTest(dated=dated):
                self.today = self.START
                subscription, _invoice = self.overdue(2)
                self.cheque_of(self.open_invoice(subscription), dated=dated)
                self.assert_grace_ends(subscription, 35)
                self.go_through(31, 32)
                self.assert_suspended_after(subscription, 35)
                self.assert_suspension_ends(subscription, 65)

    def test_a_long_cheque_after_the_days_ran_out_waits_to_the_end_of_the_period(self):
        subscription, _invoice = self.overdue(6)
        self.today = self.on_day(9)
        self.cheque_of(self.open_invoice(subscription), dated=60)
        self.assert_grace_ends(subscription, 30)
        self.go_to(30)
        self.assertEqual(subscription.status, 'founding')
        self.go_to(31)
        self.assert_suspension_ends(subscription, 90)

    def test_after_a_bounce_and_a_suspension_the_payment_day_decides_the_next_period(self):
        for paid, renewal, following in ((28, 31, (31, 60)), (38, 38, (38, 67))):
            with self.subTest(paid=paid):
                self.today = self.START
                subscription, _invoice = self.overdue(1)
                cheque = self.cheque_of(self.open_invoice(subscription), dated=20)
                self.assert_grace_ends(subscription, 26)
                self.go_to(4)
                self.today = self.on_day(5)
                self.bounce_today(cheque)
                self.go_to(5)
                self.assert_grace_ends(subscription, 10)
                self.go_to(11)
                self.assert_suspension_ends(subscription, 40)
                self.pay_on(subscription, paid)
                self.assert_paid_until(subscription, 30)
                self.assertEqual(self.offset(subscription.renewal_date), renewal)
                self.go_to(max(paid, following[0]))
                self.assertEqual(self.billed_periods(subscription), [FIRST, following])
                self.pay_on(subscription, following[0] + 2)
                self.assert_paid_until(subscription, following[1])
                self.assertEqual(self.offset(subscription.renewal_date), following[1] + 1)

    def test_a_late_payer_of_the_second_period_with_no_cheque_is_billed_from_the_payment(self):
        subscription, _invoice = self.billed()
        self.pay_on(subscription, 0)
        self.go_through(31, 38)
        self.assert_suspension_ends(subscription, 67)
        self.pay_on(subscription, 45)
        self.assert_paid_until(subscription, 74)
        self.assertEqual(self.billed_periods(subscription), [FIRST, (45, 74)])
        self.assertEqual(self.offset(subscription.renewal_date), 75)
        self.assertEqual(subscription.charge_ids.mapped('liwan_clock_resumes_on'), [False, False])

    def test_a_reissue_of_a_touched_period_gives_a_grace_that_a_long_cheque_caps_again(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.go_to(8)
        invoice.button_cancel()
        self.go_to(8)
        reissued = self.open_invoice(subscription)
        self.assertNotEqual(reissued, invoice)
        self.assert_grace_ends(subscription, 14)
        self.go_to(10)
        self.cheque_of(reissued, dated=90)
        self.assert_grace_ends(subscription, 35)
        self.assertEqual(self.billed_periods(subscription), [FIRST])

    def test_a_reissue_while_suspended_and_touched_is_paid_whole_after_the_period(self):
        subscription, invoice = self.suspended_touched()
        invoice.button_cancel()
        self.go_to(18)
        self.assertNotEqual(self.open_invoice(subscription), invoice)
        self.go_to(33)
        self.pay_on(subscription, 34)
        self.assert_paid_until(subscription, 30)
        self.go_to(34)
        self.assertEqual(self.billed_periods(subscription), [FIRST, (34, 63)])
        self.assertEqual(self.settlements(subscription), ['paid', False])

    def held_past_its_days(self):
        """A touched period, suspended on day 36 until day 75 by a cheque of day 45 that is never cleared; day 80."""
        subscription, _invoice = self.overdue(2)
        cheque = self.cheque_of(self.open_invoice(subscription), dated=45)
        self.go_through(31, 36, 46, 74, 76, 80)
        self.assert_suspension_ends(subscription, 75)
        return subscription, cheque

    def test_a_suspension_held_past_its_days_by_a_cheque_is_paid_whole_by_its_collection(self):
        subscription, cheque = self.held_past_its_days()
        self.assertEqual(self.told(subscription, 'ended'), [])
        self.collect_on(cheque, 80)
        self.assert_paid_until(subscription, 30)
        self.go_to(80)
        self.assertEqual(self.billed_periods(subscription), [FIRST, (80, 110)])

    def test_a_suspension_held_past_its_days_ends_when_the_cheque_bounces_and_keeps_the_invoice(self):
        subscription, cheque = self.held_past_its_days()
        invoice = self.open_invoice(subscription)
        self.bounce_today(cheque)
        self.go_through(80, 81)
        self.assertEqual((subscription.status, invoice.state), ('ended', 'posted'))
        self.assertEqual(self.billed_periods(subscription), [FIRST])

    def seller_acts(self, subscription, action):
        """``action`` of the Subscriptions manager, who may read no journal entry."""
        self.assertFalse(self.env['account.move'].with_user(self.manager).has_access('read'))
        self.env.invalidate_all()
        action(subscription.with_user(self.manager))
        self.env.invalidate_all()

    def test_a_seller_without_finance_rights_is_not_refused_on_an_overdue_suspension(self):
        actions = {
            'activate': (lambda record: record._liwan_manual_settle('paid otherwise', 'activate', *billing_period(self.today)), 'active'),
            'end': (lambda record: record._liwan_end('the customer left'), 'ended'),
            'edit': (lambda record: record._liwan_edit({'admin_name': 'Noura'}, 'new administrator'), 'suspended'),
        }
        for name, (action, status) in actions.items():
            with self.subTest(action=name):
                self.today = self.START
                subscription, invoice = self.suspended_untouched()
                self.cheque_of(invoice, dated=20)
                self.assert_suspension_ends(subscription, 47)
                self.today = self.on_day(48)
                self.seller_acts(subscription, action)
                self.assertEqual(subscription.status, status)
                self.assertEqual(invoice.state, 'posted')

    def test_a_seller_without_finance_rights_acts_on_a_touched_period_that_lost_its_invoice(self):
        subscription, invoice = self.suspended_touched()
        with self.finance_refuses():
            invoice.button_cancel()
            self.go_to(46)
            self.today = self.on_day(48)
            self.seller_acts(subscription, lambda record: record._liwan_edit({'admin_name': 'Noura'}, 'new administrator'))
        self.assert_suspension_ends(subscription, 46)
        self.assertEqual(self.seller_alerts(subscription), [48])

    def test_a_read_only_tenant_is_not_ended_until_it_is_active_again(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        subscription, invoice = self.suspended_untouched()
        cheque = self.cheque_of(invoice, dated=20)
        self.go_to(48)
        self.bounce_today(cheque)
        before = (subscription.status, subscription.suspension_ends_on, len(subscription.log_ids), invoice.state)
        profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        for offset in (49, 60):
            self.go_to(offset)
            self.assertEqual(
                (subscription.status, subscription.suspension_ends_on, len(subscription.log_ids), invoice.state), before,
            )
        profile.write({'status': 'active'})
        self.go_through(61, 61)
        self.assertEqual((subscription.status, invoice.state), ('ended', 'cancel'))
