# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from .common import LiwanHrCase
from odoo.addons.liwan_hr.rules import LiwanHrRule

SUNDAY = date(2026, 1, 4)
SPLIT_DAY = (('morning', 9, 12), ('lunch', 12, 13), ('afternoon', 13, 17))


@tagged('post_install', '-at_install', 'liwan')
class TestHrShiftRosterModel(LiwanHrCase):
    """Roster reading and shift planning on the models; 2026-01-04 is a Sunday, Riyadh is UTC+3."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.planning = cls.env['hr.employee.calendar']
        cls.schedule = cls._schedule('Sunday Split', SPLIT_DAY)
        cls.worker = cls._employee('Model Worker')
        cls.row = cls.planning._liwan_plan(cls.worker, cls.schedule, date(2026, 1, 1), None)

    @classmethod
    def _schedule(cls, name, lines, **values):
        return cls.env['resource.calendar'].create({
            'name': name, 'company_id': cls.company.id, 'tz': 'Asia/Riyadh',
            'attendance_ids': [
                (0, 0, {
                    'name': name, 'dayofweek': '6', 'day_period': period,
                    'hour_from': hour_from, 'hour_to': hour_to,
                })
                for period, hour_from, hour_to in lines
            ],
            **values,
        })

    @classmethod
    def _employee(cls, name, company=None):
        return cls.env['hr.employee'].create({'name': name, 'company_id': (company or cls.company).id})

    def _on_shift(self, employee, at):
        return self.planning._liwan_on_shift(employee, self.company, at)[employee.id]

    def test_on_shift_follows_the_roster_in_the_calendar_timezone(self):
        self.assertIs(self._on_shift(self.worker, datetime(2026, 1, 4, 6, 0)), True)
        self.assertIs(self._on_shift(self.worker, datetime(2026, 1, 4, 14, 0)), False)

    def test_the_local_day_of_the_calendar_decides(self):
        night_worker = self._employee('Model Night Worker')
        night = self._schedule('Sunday Night', (('morning', 0, 2),))
        self.planning._liwan_plan(night_worker, night, date(2026, 1, 1), None)
        self.assertIs(self._on_shift(night_worker, datetime(2026, 1, 3, 21, 30)), True)
        self.assertIs(self._on_shift(night_worker, datetime(2026, 1, 4, 21, 30)), False)

    def test_a_break_and_an_unplanned_day_are_off(self):
        self.assertIs(self._on_shift(self.worker, datetime(2026, 1, 4, 9, 30)), False)
        leaver = self._employee('Model Ended Worker')
        self.planning._liwan_plan(leaver, self.schedule, date(2026, 1, 1), date(2026, 1, 3))
        self.assertIs(self._on_shift(leaver, datetime(2026, 1, 4, 6, 0)), False)
        day = self.planning._liwan_day_shifts(leaver, self.company, [SUNDAY])[leaver.id][SUNDAY]
        self.assertEqual(day['shifts'], [])
        self.assertFalse(day['row'])

    def test_the_company_work_week_binds_an_employee_nobody_planned(self):
        self.company.resource_calendar_id = self.schedule
        # The planning engine leaves its default row out while another module's tests run;
        # outside tests every new employee gets one on the company work week.
        self.patch(
            type(self.env['hr.employee']), '_test_module_hr_attendance_employee_calendar_planning',
            lambda employee: True,
        )
        newcomer = self._employee('Model Newcomer')
        self.assertIs(self._on_shift(newcomer, datetime(2026, 1, 4, 6, 0)), True)
        self.assertIs(self._on_shift(newcomer, datetime(2026, 1, 4, 14, 0)), False)

    def test_a_two_week_calendar_reads_the_week_of_the_local_day(self):
        alternating = self._schedule('Alternating Sunday', (), two_weeks_calendar=True)
        alternating.write({'attendance_ids': [(0, 0, {
            'name': 'Second week', 'dayofweek': '6', 'day_period': 'morning',
            'hour_from': 9, 'hour_to': 12, 'week_type': '1',
        })]})
        employee = self._employee('Model Alternating Worker')
        self.planning._liwan_plan(employee, alternating, date(2026, 1, 1), None)
        attendance = self.env['resource.calendar.attendance']
        for sunday in (SUNDAY, SUNDAY + timedelta(days=7)):
            with self.subTest(sunday=sunday):
                self.assertIs(
                    self._on_shift(employee, datetime(sunday.year, sunday.month, sunday.day, 6, 0)),
                    attendance.get_week_type(sunday) == 1,
                )

    def test_another_company_is_not_read(self):
        other_company = self.env['res.company'].create({'name': 'Model Other Company'})
        stranger = self._employee('Model Stranger', other_company)
        self.planning.create({
            'employee_id': stranger.id, 'date_start': date(2026, 1, 1),
            'calendar_id': self._schedule('Other Sunday', SPLIT_DAY, company_id=other_company.id).id,
        })
        self.assertIs(self._on_shift(stranger, datetime(2026, 1, 4, 6, 0)), False)
        self.assertFalse(self.planning._liwan_day_shifts(stranger, self.company, [SUNDAY]).get(stranger.id))

    def test_plan_cuts_the_open_row_and_refuses_a_dated_overlap(self):
        domain = [('employee_id', '=', self.worker.id)]

        def periods():
            return [
                (row.id, row.date_start, row.date_end)
                for row in self.planning.search(domain, order='date_start, id')
            ]

        row = self.planning._liwan_plan(self.worker, self.schedule, date(2026, 2, 1), date(2026, 2, 28))
        self.assertEqual((row.date_start, row.date_end), (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(self.row.date_end, date(2026, 1, 31))
        before = periods()
        with self.assertRaises(LiwanHrRule) as refused:
            self.planning._liwan_plan(self.worker, self.schedule, date(2026, 2, 15), date(2026, 3, 15))
        self.assertEqual(refused.exception.code, 'assignment_overlap')
        self.assertEqual(periods(), before)
