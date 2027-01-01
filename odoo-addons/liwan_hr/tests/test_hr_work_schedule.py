# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, LockError
from odoo.tests import new_test_user, tagged

from .common import LiwanHrCase, set_hr_feature

WORK_SCHEDULE = '/api/v1/hr/work-schedule'
MONDAY = {'dayofweek': '0', 'day_period': 'morning', 'hour_from': 8, 'hour_to': 16, 'week_type': None}
SUNDAY = {**MONDAY, 'dayofweek': '6'}
MODULES = (
    'hr.payroll', 'hr.shifts', 'hr.warnings', 'hr.expenses',
    'hr.assets', 'hr.recruitment', 'hr.onboarding', 'hr.offboarding', 'hr.insurance',
)


@tagged('post_install', '-at_install', 'liwan')
class TestHrWorkSchedule(LiwanHrCase):
    """The company work week remains available independently of optional HR modules."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = new_test_user(
            cls.env, login='hr_base_week_mgr', password='hr_base_week_mgr_pass_123',
            groups='liwan_core.group_employee',
        )
        permissions = cls.env['liwan.access.permission'].search([
            ('key', 'in', ['hr.employees.read', 'hr.employees.manage']),
        ])
        role = cls.env['liwan.access.role'].create({
            'key': 'test_hr_base_week_manager', 'name_ar': 'Base work week manager',
            'type': 'custom', 'assignable': True, 'permission_ids': [Command.set(permissions.ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.manager, [{
            'role_id': role.id, 'company_id': cls.company.id,
        }])
        cls.calendar = cls.company.resource_calendar_id
        cls.calendar.write({
            'name': 'Company work week', 'tz': 'UTC',
            'attendance_ids': [Command.clear(), *[Command.create({'name': '8 - 16', **line}) for line in [SUNDAY, MONDAY]]],
        })
        cls.worker = cls.env['hr.employee'].create({'name': 'Base Week Worker', 'company_id': cls.company.id})
        cls.alternate = cls._calendar(cls.company, 'Alternate work week', [MONDAY])
        cls.other_company = cls.env['res.company'].create({'name': 'Other work week company'})
        cls.foreign = cls._calendar(cls.other_company, 'Foreign work week', [MONDAY])

    @classmethod
    def _calendar(cls, company, name, attendances):
        return cls.env['resource.calendar'].create({
            'name': name, 'company_id': company.id, 'tz': 'UTC',
            'attendance_ids': [Command.create({'name': '8 - 16', **line}) for line in attendances],
        })

    def _as_manager(self):
        self.authenticate('hr_base_week_mgr', 'hr_base_week_mgr_pass_123')

    def _modules_off(self):
        for module in MODULES:
            set_hr_feature(self, module, False)

    def test_base_manager_reads_and_edits_with_every_module_off(self):
        self._modules_off()
        self._as_manager()
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(self.manager, 'hr.shifts.manage'))
        response = self.api('GET', WORK_SCHEDULE)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['default_schedule']['id'], self.calendar.id)
        self.assertEqual(response.json()['default_schedule']['attendances'], [MONDAY, SUNDAY])
        updated = self.api('PATCH', WORK_SCHEDULE, {
            'default_schedule_id': self.calendar.id, 'tz': 'Asia/Riyadh', 'attendances': [MONDAY],
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()['default_schedule']['attendances'], [MONDAY])
        self.assertEqual(updated.json()['default_schedule']['tz'], 'Asia/Riyadh')
        self.assertEqual(self.company.resource_calendar_id, self.calendar)
        self.assertEqual(self.worker.resource_calendar_id, self.calendar)
        # This is the stock leave engine, on the calendar edited through the base API.
        leave = self.env['hr.leave'].create({
            'employee_id': self.worker.id,
            'holiday_status_id': self.env.ref('hr_holidays.l10n_sa_leave_type_sick_leave_0').id,
            'request_date_from': date(2026, 11, 1), 'request_date_to': date(2026, 11, 2),
        })
        self.assertEqual(leave.number_of_days, 1)

    def test_base_manager_has_stock_calendar_and_attendance_acl(self):
        self._modules_off()
        calendar = self.calendar.with_user(self.manager)
        calendar.write({'tz': 'Asia/Riyadh'})
        calendar.write({'attendance_ids': [Command.clear(), Command.create({'name': '8 - 16', **MONDAY})]})
        self.assertEqual(calendar.attendance_ids.mapped('dayofweek'), ['0'])
        self.assertEqual(calendar.tz, 'Asia/Riyadh')

    def test_base_manager_cannot_write_other_company_settings(self):
        for vals in ({'vat': '300000000000003'}, {'user_ids': [Command.link(self.manager.id)]},
                     {'currency_id': self.env.ref('base.USD').id}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                self.company.with_user(self.manager).write(vals)

    def test_switching_default_retains_existing_employee_schedules(self):
        self._modules_off()
        self._as_manager()
        saved = self.api('PUT', WORK_SCHEDULE + '/default', {'default_schedule_id': self.alternate.id})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()['default_schedule']['id'], self.alternate.id)
        self.assertEqual(self.worker.resource_calendar_id, self.calendar)
        self.assertEqual(self.company.resource_calendar_id, self.alternate)
        new_employee = self.env['hr.employee'].create({'name': 'New Week Worker', 'company_id': self.company.id})
        self.assertEqual(new_employee.resource_calendar_id, self.alternate)
        self.assertEqual(saved.json()['other_schedule_employee_count'], self.env['hr.employee'].search_count([
            ('company_id', '=', self.company.id), ('resource_calendar_id', '!=', self.alternate.id),
        ]))

    def test_editing_a_replaced_default_is_a_conflict(self):
        self._as_manager()
        self.assertEqual(self.api('PUT', WORK_SCHEDULE + '/default', {
            'default_schedule_id': self.alternate.id,
        }).status_code, 200)
        stale = self.api('PATCH', WORK_SCHEDULE, {'default_schedule_id': self.calendar.id, 'name': 'Stale edit'})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'), stale.text)
        self.assertEqual(self.calendar.name, 'Company work week')
        self.assertEqual(self.alternate.name, 'Alternate work week')

    def test_default_choices_and_switch_stay_in_current_company(self):
        self.manager.company_ids = [Command.link(self.other_company.id)]
        archived = self._calendar(self.company, 'Archived week', [MONDAY])
        archived.active = False
        generated = self._calendar(self.company, 'Generated week', [MONDAY])
        generated.auto_generate = True
        self._as_manager()
        body = self.api('GET', WORK_SCHEDULE).json()
        choices = {row['id'] for row in body['choices']}
        self.assertIn(self.calendar.id, choices)
        self.assertIn(self.alternate.id, choices)
        for invalid in (self.foreign, archived, generated):
            self.assertNotIn(invalid.id, choices)
            response = self.api('PUT', WORK_SCHEDULE + '/default', {'default_schedule_id': invalid.id})
            self.assertEqual((response.status_code, response.json()['field']), (422, 'default_schedule_id'), response.text)
        self.assertEqual(self.company.resource_calendar_id, self.calendar)
        with self.assertRaises(AccessError):
            self.other_company.with_user(self.manager).with_company(self.company)._liwan_write_default_schedule(self.foreign)

    def test_disabled_hr_and_missing_capability_close_all_operations(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        for method, path, payload in (
            ('GET', WORK_SCHEDULE, None),
            ('PATCH', WORK_SCHEDULE, {'default_schedule_id': self.calendar.id, 'name': 'Denied'}),
            ('PUT', WORK_SCHEDULE + '/default', {'default_schedule_id': self.alternate.id}),
        ):
            self.assertEqual(self.api(method, path, payload).status_code, 403)
        self._as_manager()
        set_hr_feature(self, 'hr.enabled', False)
        self.assertEqual(self.api('GET', WORK_SCHEDULE).status_code, 403)
        self.assertEqual(self.api('PATCH', WORK_SCHEDULE, {
            'default_schedule_id': self.calendar.id, 'name': 'Denied',
        }).status_code, 403)
        self.assertEqual(self.api('PUT', WORK_SCHEDULE + '/default', {
            'default_schedule_id': self.alternate.id,
        }).status_code, 403)

    def test_invalid_payloads_never_change_the_default(self):
        self._as_manager()
        for payload in ({'name': 'Missing id'}, {'default_schedule_id': True, 'name': 'Boolean id'},
                        {'default_schedule_id': self.calendar.id},
                        {'default_schedule_id': self.calendar.id, 'active': False}):
            response = self.api('PATCH', WORK_SCHEDULE, payload)
            self.assertEqual(response.status_code, 422, response.text)
        for payload in ({}, {'default_schedule_id': 0}, {'default_schedule_id': self.alternate.id, 'name': 'Extra'}):
            response = self.api('PUT', WORK_SCHEDULE + '/default', payload)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.company.resource_calendar_id, self.calendar)

    def test_work_week_route_refuses_and_omits_colour(self):
        self._as_manager()
        refused = self.api('PATCH', WORK_SCHEDULE, {'default_schedule_id': self.calendar.id, 'color': 'teal'})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'color'), refused.text)
        self.assertNotIn('color', self.api('GET', WORK_SCHEDULE).json()['default_schedule'])

    def test_contended_schedule_mutations_return_reloadable_conflict(self):
        self.env['liwan.access.service']._liwan_replace_assignments(self.manager, [{
            'role_id': self.env.ref('liwan_hr.role_hr_manager').id, 'company_id': self.company.id,
        }])
        self._as_manager()
        for method, path, payload in (
            ('PATCH', WORK_SCHEDULE, {'default_schedule_id': self.calendar.id, 'name': 'Contended edit'}),
            ('PUT', WORK_SCHEDULE + '/default', {'default_schedule_id': self.alternate.id}),
            ('PATCH', f'/api/v1/hr/shifts/schedules/{self.alternate.id}', {'name': 'Contended shift edit'}),
            ('POST', f'/api/v1/hr/shifts/schedules/{self.alternate.id}/archive', {}),
        ):
            with self.subTest(method=method, path=path), patch.object(
                type(self.company), 'lock_for_update', side_effect=LockError('Concurrent company work-schedule edit'),
            ):
                response = self.api(method, path, payload)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), response.text)
        self.assertEqual(self.company.resource_calendar_id, self.calendar)
        self.assertEqual(self.calendar.name, 'Company work week')
        self.assertEqual(self.alternate.name, 'Alternate work week')
        self.assertTrue(self.alternate.active)

    def test_company_default_cannot_be_edited_or_archived_in_shifts(self):
        self.env['liwan.access.service']._liwan_replace_assignments(self.manager, [{
            'role_id': self.env.ref('liwan_hr.role_hr_manager').id, 'company_id': self.company.id,
        }])
        self._as_manager()
        for method, suffix, payload in (('PATCH', '', {'name': 'Wrong editor'}), ('POST', '/archive', {})):
            response = self.api(method, f'/api/v1/hr/shifts/schedules/{self.calendar.id}' + suffix, payload)
            self.assertEqual((response.status_code, response.json()['field']), (422, 'default_schedule_id'), response.text)
            self.assertIn('/settings/apps/hr?tab=leave#work-week', response.json()['message'])
        self.assertTrue(self.calendar.active)
        self.assertEqual(self.calendar.name, 'Company work week')

    def test_retained_shift_assignment_is_counted_when_shifts_are_off(self):
        self._modules_off()
        self._as_manager()
        self.assertEqual(self.worker.resource_calendar_id, self.calendar)
        # Cached install templates can already contain employees on other schedules.
        # Hold the company day fixed and isolate our worker's exact contribution.
        with patch('odoo.addons.liwan_hr.controllers.hr_work_schedule.fields.Date.context_today', return_value=date(2026, 11, 2)):
            before = self.api('GET', WORK_SCHEDULE)
            self.assertEqual(before.status_code, 200, before.text)
            baseline = before.json()['other_schedule_employee_count']
            row = self.env['hr.employee.calendar'].create({
                'employee_id': self.worker.id, 'calendar_id': self.alternate.id,
                'date_start': date(2026, 11, 1), 'date_end': date(2026, 11, 30),
            })
            response = self.api('GET', WORK_SCHEDULE)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['other_schedule_employee_count'], baseline + 1)
            self.assertEqual(row.calendar_id, self.alternate)
            self.assertEqual(row.date_end, date(2026, 11, 30))
            self.assertEqual(self.worker._get_work_days_data_batch(
                datetime(2026, 11, 1), datetime(2026, 11, 2, 23, 59, 59), compute_leaves=False,
            )[self.worker.id]['days'], 1)
            row.calendar_id = self.calendar
            restored = self.api('GET', WORK_SCHEDULE)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()['other_schedule_employee_count'], baseline)
            self.assertEqual(row.date_start, date(2026, 11, 1))
            self.assertEqual(row.date_end, date(2026, 11, 30))
