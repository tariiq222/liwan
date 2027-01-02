# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.35.0 migration: one pending shift request per employee, and the schedule of an applied one."""
import importlib.util
from datetime import date
from pathlib import Path

from odoo.tests import TransactionCase, tagged
from odoo.tools import SQL

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.35.0'
PREVIOUS = '19.0.1.34.0'
REQUEST = 'liwan.hr.shift.request'
START = date(2026, 11, 2)
END = date(2026, 11, 30)


def load_migration(filename):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), MIGRATION / filename)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestHrShiftRequestMigration(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.refuse_duplicates = load_migration('pre-refuse-duplicate-pending-requests.py')
        cls.fill_schedule = load_migration('post-fill-applied-schedule.py')
        cls.schedule = cls.env['resource.calendar'].create({'name': 'Planned Shift', 'company_id': cls.env.company.id})

    def _request(self, employee=None, **values):
        employee = employee or self.env['hr.employee'].create({'name': 'Migrated Worker', 'company_id': self.env.company.id})
        return self.env[REQUEST].create({
            'employee_id': employee.id, 'requested_by_id': self.env.uid, 'date_start': START, 'date_end': END,
            'note': 'Mornings only, please', **values,
        })

    def _migrate(self, migration, version=PREVIOUS):
        self.env.flush_all()
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_duplicate_pending_requests_stop_the_upgrade(self):
        requests = self.env[REQUEST]
        index = type(requests)._one_pending_per_employee.full_name(requests)
        self.env.cr.execute(SQL('DROP INDEX %s', SQL.identifier(index)))
        first = self._request()
        self._migrate(self.refuse_duplicates)
        self._request(first.employee_id)
        with self.assertRaisesRegex(ValueError, rf'\b{first.employee_id.id}\b'):
            self._migrate(self.refuse_duplicates)
        with self.assertQueryCount(0):
            self.refuse_duplicates.migrate(self.env.cr, False)

    def test_an_applied_request_takes_the_schedule_of_its_assignment(self):
        decided = {'state': 'applied', 'decided_by_id': self.env.uid, 'decided_at': '2026-11-01 08:00:00'}
        planned, gone, pending = self._request(**decided), self._request(**decided), self._request()
        planned.assignment_id = self.env['hr.employee.calendar']._liwan_plan(planned.employee_id, self.schedule, START, END)
        self.env.flush_all()
        with self.assertQueryCount(0):
            self.fill_schedule.migrate(self.env.cr, False)
        for _run in range(2):
            self._migrate(self.fill_schedule)
            self.assertEqual(planned.schedule_id, self.schedule)
            self.assertFalse((gone | pending).schedule_id)
        planned.assignment_id.calendar_id = self.schedule.copy({'name': 'Later Shift'})
        self._migrate(self.fill_schedule)
        self.assertEqual(planned.schedule_id, self.schedule)
