# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The presence and the return date of a person on leave follow the leave module, wherever stock hr_holidays writes them."""
from datetime import date, timedelta

from odoo.tests import tagged

from .common import set_hr_feature
from .leave_cancellation_case import LeaveCancellationCase


@tagged('post_install', '-at_install', 'liwan')
class TestLeavePresence(LeaveCancellationCase):
    """The readable half is the canary of the two overrides: it fails when stock stops computing these through them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        today = date.today()
        cls.env['hr.leave'].create({
            'employee_id': cls.staff.id, 'holiday_status_id': cls.kind.id,
            'request_date_from': today - timedelta(days=7), 'request_date_to': today + timedelta(days=7),
        }).action_approve()

    def _statuses(self):
        self.env.invalidate_all()
        return self.employee.im_status, self.employee.partner_id.im_status

    def _absences(self):
        """``leave_date_to`` of every record that carries it, and ``is_absent`` of the two employee models."""
        self.env.invalidate_all()
        public = self.env['hr.employee.public'].browse(self.staff.id)
        dates = [record.leave_date_to for record in (self.staff, public, self.employee, self.employee.partner_id)]
        return dates, [self.staff.is_absent, public.is_absent]

    def test_a_readable_leave_module_marks_the_person_on_leave(self):
        for enabled, retained in ((True, False), (False, True)):
            set_hr_feature(self, 'hr.leave', enabled, retained=retained)
            with self.subTest(enabled=enabled, retained=retained):
                self.assertEqual(self._statuses(), ('leave_offline', 'leave_offline'))
                dates, absent = self._absences()
                self.assertTrue(all(dates), dates)
                self.assertEqual(absent, [True, True])

    def test_nobody_is_on_leave_while_the_module_is_off(self):
        set_hr_feature(self, 'hr.leave', False)
        self.assertEqual(self._statuses(), ('offline', 'offline'))
        self.assertEqual(self._absences(), ([False] * 4, [False, False]))

    def test_an_online_colleague_stays_online_while_the_module_is_off(self):
        self.env['mail.presence'].create({'user_id': self.employee.id, 'status': 'online'})
        set_hr_feature(self, 'hr.leave')
        self.assertEqual(self._statuses(), ('leave_online', 'leave_online'))
        set_hr_feature(self, 'hr.leave', False)
        self.assertEqual(self._statuses(), ('online', 'online'))
