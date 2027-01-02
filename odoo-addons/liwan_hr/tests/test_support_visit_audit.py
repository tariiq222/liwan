# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import api
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.liwan_platform.tests.test_support_visit_audit import (
    SupportVisitAuditCase,
)


@tagged('post_install', '-at_install', 'liwan')
class TestSupportVisitHrAudit(SupportVisitAuditCase):
    def setUp(self):
        super().setUp()
        self.settings = self.env['liwan.hr.payroll.settings']._liwan_save(self.env.company, {'day_divisor': 30})

    def _event(self, user=None, context=None):
        return self.env['liwan.hr.audit.event'].with_user(user or self.worker).with_context(context or {})._liwan_log(
            'payroll_settings_changed', self.settings, before={'day_divisor': '29'},
        )

    def test_hr_events_keep_the_two_actual_employees_and_do_not_grant_the_customer_a_role(self):
        first, second = self._visit(), self._visit(8, 'عمر خالد')
        ordinary = self._event()
        with self._request(first):
            first_event = self._event()
        with self._request(second):
            second_event = self._event()
        self.assertFalse(self._links(ordinary))
        self.assertEqual(first_event.create_uid, second_event.create_uid)
        self.assertEqual(self._links(first_event).visit_id.employee_id, 7)
        self.assertEqual(self._links(second_event).visit_id.employee_id, 8)
        with self.assertRaises(AccessError):
            self._event(self.person)

    def test_hr_event_changes_and_private_link_roll_back_together(self):
        visit = self._visit()
        with self._request(visit), self.assertRaisesRegex(RuntimeError, 'HR rollback'), self.env.cr.savepoint():
            event = self._event()
            event_id, changes = event.id, event.change_ids.ids
            self.assertTrue(changes)
            self.assertEqual(self._links(event).visit_id, visit)
            message = 'HR rollback'
            raise RuntimeError(message)
        self.assertFalse(self.env['liwan.hr.audit.event'].browse(event_id).exists())
        self.assertFalse(self.env['liwan.hr.audit.change'].browse(changes).exists())
        self.assertFalse(self._links())

    def test_postcommit_refusal_keeps_the_verified_employee_on_the_new_cursor(self):
        visit = self._visit()
        run = self.env['hr.payslip.run'].create({
            'name': 'Support audit refusal', 'date_start': date(2026, 11, 1), 'date_end': date(2026, 11, 30),
            'company_id': self.env.company.id,
        })
        self.env.flush_all()
        with self._request(visit):
            self.env['liwan.hr.audit.event'].with_user(self.worker)._liwan_log_refused_write(
                'run_write_refused', run, ('date_start',),
            )
            # Odoo runs postcommit while this same request remains on the stack.
            self.env.cr.postcommit.run()
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, api.SUPERUSER_ID, {})
            event = env['liwan.hr.audit.event'].search([('action', '=', 'run_write_refused'), ('res_id', '=', run.id)])
            self.assertEqual(len(event), 1)
            link = env['liwan.support.visit.audit'].search([('audit_model', '=', event._name), ('audit_id', '=', event.id)])
            self.assertEqual(link.visit_id.id, visit.id)
            self.assertEqual(link.visit_id.employee_id, 7)
            self.assertEqual(event.change_ids.mapped('field_name'), ['date_start'])
