# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from decimal import Decimal

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_hr.models.payroll_math import (
    calendar_days,
    covered_periods,
    day_amount,
    overlap_days,
    paid_days,
    regular_deductions,
)

NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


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

    def test_overlap_days(self):
        self.assertEqual(overlap_days(date(2026, 11, 20), date(2026, 11, 22), *NOVEMBER), Decimal(3))
        self.assertEqual(overlap_days(date(2026, 11, 28), date(2026, 12, 3), *NOVEMBER), Decimal(3))
        self.assertEqual(
            overlap_days(date(2026, 11, 20), date(2026, 11, 20), *NOVEMBER, half_day=True), Decimal('0.5'))
        self.assertEqual(overlap_days(date(2026, 10, 10), date(2026, 10, 12), *NOVEMBER), Decimal(0))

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
