# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from decimal import Decimal

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_hr.models.payroll_math import (
    calendar_days,
    covered_periods,
    day_amount,
    leave_day_shares,
    paid_days,
    regular_deductions,
)

NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


def leave_days(*args):
    """The days a leave covers in a window: the sum of its per-day shares."""
    return sum(leave_day_shares(*args).values(), Decimal(0))


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollDayMath(TransactionCase):

    def test_paid_days(self):
        november = date(2026, 11, 1), date(2026, 11, 30)
        december = date(2026, 12, 1), date(2026, 12, 31)
        february = date(2027, 2, 1), date(2027, 2, 28)
        self.assertEqual(paid_days(*november, 15, 30), 15)
        self.assertEqual(paid_days(*december, 31, 30), 30)
        self.assertEqual(paid_days(*february, 28, 30), 30)
        self.assertEqual(paid_days(*february, 14, 30), 14)
        self.assertEqual(paid_days(*december, 10, 30), 10)
        self.assertEqual(paid_days(*november, 0, 30), 0)

    def test_contract_coverage_clips_departure_and_merges_duplicates_but_not_gaps(self):
        first = (date(2026, 10, 1), date(2026, 11, 13))
        renewed = (date(2026, 11, 15), None)
        departure = date(2026, 11, 20)
        periods = covered_periods(NOVEMBER[0], departure, (renewed, first, first))
        self.assertEqual(periods, [(NOVEMBER[0], first[1]), (renewed[0], departure)])
        self.assertEqual(calendar_days(periods), 19)

    def test_leave_days(self):
        self.assertEqual(leave_days(date(2026, 11, 20), date(2026, 11, 22), *NOVEMBER), Decimal(3))
        self.assertEqual(leave_days(date(2026, 11, 28), date(2026, 12, 3), *NOVEMBER), Decimal(3))
        self.assertEqual(leave_days(date(2026, 10, 10), date(2026, 10, 12), *NOVEMBER), Decimal(0))

    def test_leave_days_takes_half_of_each_flagged_edge_day(self):
        three_days = (date(2026, 11, 20), date(2026, 11, 22))
        one_day = (date(2026, 11, 20), date(2026, 11, 20))
        cases = (
            # (leave, half_first_day, half_last_day, days)
            (one_day, True, False, '0.5'),  # one day, same period at both ends
            (one_day, False, False, '1'),  # one day, morning to afternoon
            (three_days, False, False, '3'),  # morning to afternoon
            (three_days, True, False, '2.5'),  # afternoon to afternoon
            (three_days, False, True, '2.5'),  # morning to morning
            (three_days, True, True, '2'),  # afternoon to morning
        )
        for leave, half_first_day, half_last_day, days in cases:
            with self.subTest(leave=leave, half_first_day=half_first_day, half_last_day=half_last_day):
                self.assertEqual(leave_days(*leave, *NOVEMBER, half_first_day, half_last_day), Decimal(days))
        # No intersection stays empty whatever the edges say.
        self.assertEqual(leave_days(date(2026, 10, 10), date(2026, 10, 12), *NOVEMBER, True, True), Decimal(0))

    def test_leave_day_shares_gives_each_day_its_own_share(self):
        shares = leave_day_shares(date(2026, 6, 1), date(2026, 6, 3), date(2026, 6, 1), date(2026, 6, 30), False, True)
        self.assertEqual(shares, {
            date(2026, 6, 1): Decimal(1), date(2026, 6, 2): Decimal(1), date(2026, 6, 3): Decimal('0.5'),
        })
        # A single half day is one 0.5 entry; a leave outside the window has none.
        one_day = date(2026, 6, 3)
        self.assertEqual(leave_day_shares(one_day, one_day, one_day, one_day, True), {one_day: Decimal('0.5')})
        self.assertEqual(leave_day_shares(one_day, one_day, *NOVEMBER, True), {})

    def test_leave_days_ignores_a_half_edge_the_window_cuts_off(self):
        # October 29 to December 3: November holds the 30 days between the two edge days.
        long_leave = (date(2026, 10, 29), date(2026, 12, 3))
        self.assertEqual(leave_days(*long_leave, *NOVEMBER, True, True), Decimal(30))
        # October 29 to November 3 keeps only its last edge in November (1, 2 and 3 November, the last one half).
        starts_before = (date(2026, 10, 29), date(2026, 11, 3))
        self.assertEqual(leave_days(*starts_before, *NOVEMBER, True, True), Decimal('2.5'))
        # November 28 to December 3 keeps only its first edge in November (28, 29 and 30 November, the first one half).
        ends_after = (date(2026, 11, 28), date(2026, 12, 3))
        self.assertEqual(leave_days(*ends_after, *NOVEMBER, True, True), Decimal('2.5'))
        # A window that ends on the leave's last day keeps that edge.
        self.assertEqual(leave_days(*ends_after, date(2026, 11, 1), date(2026, 12, 3), True, True), Decimal(5))

    def test_cumulative_unpaid_and_absence_deductions_round_once(self):
        # Two partial deductions add up to the rounded day rate, not two independent half-day rounds.
        amounts = regular_deductions(Decimal('3000.28'), Decimal('200.02'), 2, 2, Decimal('0.5'), Decimal('0.5'), 30)
        self.assertEqual(amounts, (Decimal('50.00'), Decimal('50.01')))

    def test_mixed_unpaid_leave_and_absence_cancel_rounded_pay_when_february_is_fully_covered(self):
        # Preserve the configured rate on the leave; deduction for the remaining absence balances the month.
        amounts = regular_deductions(Decimal(4800), Decimal(4800), 28, 30, Decimal(14), Decimal(14), 30)
        self.assertEqual(amounts, (Decimal('2240.00'), Decimal('2560.00')))

    def test_day_amount(self):
        self.assertEqual(day_amount(Decimal(12000), Decimal(3), 30), Decimal('1200.00'))
        self.assertEqual(day_amount(Decimal(10000), Decimal(1), 30), Decimal('333.33'))
