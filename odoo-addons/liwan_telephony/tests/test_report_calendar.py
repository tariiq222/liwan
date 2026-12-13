# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_telephony.models.telephony_report_calendar import (
    next_run,
    report_period,
)


@tagged('post_install', '-at_install', 'liwan')
class TestReportCalendar(TransactionCase):
    def test_leap_month_and_week_are_previous_complete_periods(self):
        self.assertEqual(report_period('monthly', datetime(2028, 3, 1, 5), 'Asia/Riyadh'), (date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual(report_period('weekly', datetime(2026, 12, 14, 5), 'Asia/Riyadh'), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(report_period('daily', datetime(2026, 12, 14, 5), 'Asia/Riyadh'), (date(2026, 12, 13), date(2026, 12, 13)))

    def test_dst_never_schedules_second_fold_and_moves_spring_gap_forward(self):
        self.assertEqual(next_run('daily', '01:30', 'America/New_York', datetime(2026, 11, 1, 5, 31)), datetime(2026, 11, 2, 6, 30))
        self.assertEqual(next_run('daily', '02:30', 'America/New_York', datetime(2026, 3, 8, 5)), datetime(2026, 3, 8, 7, 30))

    def test_next_occurrence_is_strictly_future_without_backfill(self):
        self.assertEqual(next_run('monthly', '08:00', 'Asia/Riyadh', datetime(2026, 12, 12)), datetime(2027, 1, 1, 5))
        self.assertEqual(next_run('weekly', '08:00', 'Asia/Riyadh', datetime(2026, 12, 14, 5)), datetime(2026, 12, 21, 5))
