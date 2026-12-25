# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .leave_cancellation_case import LeaveCancellationCase
from odoo.addons.liwan_api.controllers.common import ApiError


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveSettings(LeaveCancellationCase):
    def test_default_policy_does_not_create_row(self):
        model = self.env['liwan.hr.leave.settings'].with_user(self.employee)
        self.assertEqual(model._liwan_effective_policy(self.env.company), 'manager_approval')
        self.assertFalse(model.search([]))

    def test_config_only_role_has_no_hr_reads(self):
        user = self._user_with_leave_role('leave_config_only', 'Leave config', ['hr.leave.config'])
        model = self.env['liwan.hr.leave.settings'].with_user(user)
        row = model.action_save('direct_employee', 0)
        self.assertEqual(row.revision, 1)
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(user, 'hr.employees.read'))
        self.authenticate(user.login, user.login + '_pass_123')
        result = self.api('GET', '/api/v1/hr/leave/settings')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {'cancellation_policy': 'direct_employee', 'approval_mode': 'manager_then_hr', 'revision': 1})
        self.assertEqual(self.api('GET', '/api/v1/hr/leave/balances').status_code, 403)

    def test_policy_company_and_revision_fences(self):
        model = self.env['liwan.hr.leave.settings'].with_user(self.manager)
        row = model.action_save('manager_only', 0)
        with self.assertRaises(ApiError) as error:
            model.action_save('direct_employee', 0)
        self.assertEqual(error.exception.status, 409)
        with self.assertRaises(AccessError):
            row.with_user(self.employee).write({'cancellation_policy': 'direct_employee', 'revision': 1})
        self.env['liwan.access.service']._liwan_replace_assignments(self.manager, [])
        with self.assertRaises(AccessError):
            model.action_save('manager_only', 1)

    def test_approval_mode_default_without_row(self):
        user = self._user_with_leave_role('leave_mode_default', 'Leave config', ['hr.leave.config'])
        self.authenticate(user.login, user.login + '_pass_123')
        result = self.api('GET', '/api/v1/hr/leave/settings')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {'cancellation_policy': 'manager_approval', 'approval_mode': 'manager_then_hr', 'revision': 0})
        self.assertFalse(self.env['liwan.hr.leave.settings'].search([]))

    def test_config_holder_patches_approval_mode_with_revision(self):
        user = self._user_with_leave_role('leave_mode_config', 'Leave config', ['hr.leave.config'])
        self.authenticate(user.login, user.login + '_pass_123')
        path = '/api/v1/hr/leave/settings'
        payload = {'cancellation_policy': 'manager_approval', 'approval_mode': 'hr_only', 'revision': 0}
        saved = self.api('PATCH', path, payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json(), {**payload, 'revision': 1})
        stale = self.api('PATCH', path, {**payload, 'approval_mode': 'manager_then_hr'})
        self.assertEqual(stale.status_code, 409, stale.text)
        kept = self.api('PATCH', path, {'cancellation_policy': 'manager_only', 'revision': 1})
        self.assertEqual(kept.status_code, 200, kept.text)
        self.assertEqual((kept.json()['approval_mode'], kept.json()['revision']), ('hr_only', 2))
        changed = self.api('PATCH', path, {'cancellation_policy': 'manager_only', 'approval_mode': 'manager_then_hr', 'revision': 2})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()['approval_mode'], changed.json()['revision']), ('manager_then_hr', 3))

    def test_approval_mode_refused_without_capability(self):
        user = self._user_with_leave_role('leave_mode_reader', 'Read only', ['hr.leave.read', 'hr.employees.read'])
        self.authenticate(user.login, user.login + '_pass_123')
        result = self.api('PATCH', '/api/v1/hr/leave/settings', {'cancellation_policy': 'manager_approval', 'approval_mode': 'hr_only', 'revision': 0})
        self.assertEqual(result.status_code, 403, result.text)
        with self.assertRaises(AccessError):
            self.env['liwan.hr.leave.settings'].with_user(user).action_save('manager_approval', 0, approval_mode='hr_only')
        self.assertFalse(self.env['liwan.hr.leave.settings'].search([]))

    def test_invalid_approval_mode_is_rejected(self):
        self._as_manager()
        for value in ('manager_only', '', None):
            result = self.api('PATCH', '/api/v1/hr/leave/settings', {'cancellation_policy': 'manager_approval', 'approval_mode': value, 'revision': 0})
            self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'invalid', 'approval_mode'), result.text)
        with self.assertRaises(ApiError) as error:
            self.env['liwan.hr.leave.settings'].with_user(self.manager).action_save('manager_approval', 0, approval_mode='manager_only')
        self.assertEqual(error.exception.status, 422)
        self.assertFalse(self.env['liwan.hr.leave.settings'].search([]))

    def test_existing_trusted_vendor_support_retains_configuration_access(self):
        support = new_test_user(self.env, login='leave_support_config', password='support_leave_123', groups='liwan_core.group_vendor_support')
        self.assertTrue(self.env['liwan.access.service']._liwan_has_capability(support, 'hr.leave.config'))
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(support, 'hr.employees.read'))
        self.authenticate(support.login, 'support_leave_123')
        current = self.api('GET', '/api/v1/hr/leave/settings')
        self.assertEqual(current.status_code, 200, current.text)
        saved = self.api('PATCH', '/api/v1/hr/leave/settings', {'cancellation_policy': 'manager_only', 'revision': current.json()['revision']})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()['cancellation_policy'], 'manager_only')

    def test_vendor_support_user_reaches_leave_settings_and_no_hr_content(self):
        new_test_user(self.env, login='leave_support_live', password='support_live_123', groups='liwan_core.group_vendor_support')
        self.authenticate('leave_support_live', 'support_live_123')
        self.assertEqual(self.api('GET', '/api/v1/hr/leave/settings').status_code, 200)
        for path in ('/api/v1/hr/payroll/runs', '/api/v1/hr/warnings', '/api/v1/hr/insurance/plans'):
            result = self.api('GET', path)
            self.assertEqual((result.status_code, result.json()['code']), (403, 'forbidden'), path)

    def test_system_admin_and_ordinary_custom_roles_need_explicit_config(self):
        admin = new_test_user(self.env, login='leave_system_config', groups='base.group_system')
        custom = self._user_with_leave_role('leave_read_config', 'Read only', ['hr.leave.read', 'hr.employees.read'])
        for user in (admin, custom):
            self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(user, 'hr.leave.config'))
            with self.assertRaises(AccessError):
                self.env['liwan.hr.leave.settings'].with_user(user).action_save('direct_employee', 0)

    def test_the_effective_settings_refuse_whoever_cannot_read_them(self):
        """A hidden row never passes for the defaults: the caller is refused instead."""
        settings = self.env['liwan.hr.leave.settings']
        row = settings.create({'company_id': self.env.company.id, 'cancellation_policy': 'manager_only', 'approval_mode': 'hr_only'})
        reader = self._user_with_leave_role('leave_mode_effective', 'Read only', ['hr.leave.read', 'hr.employees.read'])
        self.assertEqual(settings.with_user(reader)._liwan_effective_approval_mode(self.env.company), 'hr_only')
        outsider = self._user_with_leave_role('leave_mode_hidden', 'Employees only', ['hr.employees.read'])
        for method in ('_liwan_effective_approval_mode', '_liwan_effective_policy'):
            with self.assertRaises(AccessError):
                getattr(settings.with_user(outsider), method)(self.env.company)
        self.assertFalse(row.with_user(outsider).has_access('read'))
