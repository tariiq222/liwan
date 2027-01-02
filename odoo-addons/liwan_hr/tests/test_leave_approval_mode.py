# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanHrCase, set_hr_feature, use_hr_decision_path
from .leave_approval_case import APPROVE_ONLY, LeaveApprovalCase
from odoo.addons.liwan_api.controllers.common import REPLAYED_BY_ODOO, ApiError
from odoo.addons.liwan_api.tests.common import CompanyIsolationCase, WorkingCompanyCase

LEAVES = '/api/v1/hr/leave/requests'
FIRST = 'hr.leave_awaits_first_approval'
FINAL = 'hr.leave_awaits_final_approval'
ALONE = 'HR approved alone because the employee has no eligible direct manager.'
BOTH = 'The direct manager also approved for HR.'


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalMode(LiwanHrCase):
    """Who decides a leave no approval process governs, in each approval mode."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        company.country_id = cls.env.ref('base.sa')
        cls.boss = cls._user('lam_boss', ['liwan_core.role_employee'])
        cls.stranger = cls._user('lam_other', ['liwan_core.role_employee'])
        cls.hr = cls._user('lam_hr', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.hr_two = cls._user('lam_hr2', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.employee, [
            {'role_id': cls.env.ref('liwan_core.role_employee').id, 'company_id': company.id},
        ])
        Employee = cls.env['hr.employee']
        for user in (cls.hr, cls.hr_two, cls.stranger):
            Employee.create({'name': user.name, 'user_id': user.id, 'company_id': company.id})
        # The manager has no employee record in the company: their right and their reading follow the user.
        cls.staff = Employee.search([('user_id', '=', cls.employee.id)], limit=1) or Employee.create({
            'name': 'Sara', 'user_id': cls.employee.id, 'company_id': company.id,
        })
        cls.staff.leave_manager_id = cls.boss
        cls.annual = cls.env.ref('hr_holidays.leave_type_paid_time_off')
        cls.annual.leave_validation_type = 'both'
        cls.env['hr.leave.allocation'].create({
            'employee_id': cls.staff.id, 'holiday_status_id': cls.annual.id, 'number_of_days': 30,
            'date_from': date.today().replace(month=1, day=1),
        }).action_approve()

    @classmethod
    def _user(cls, login, roles):
        user = new_test_user(cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': cls.env.ref(role).id, 'company_id': cls.env.company.id} for role in roles
        ])
        return user

    def _as(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _set_mode(self, mode):
        settings = self.env['liwan.hr.leave.settings']
        row = settings.search([('company_id', '=', self.env.company.id)])
        if row:
            row.approval_mode = mode
        else:
            settings.create({'company_id': self.env.company.id, 'approval_mode': mode})

    def _file(self, weeks=0):
        self._as(self.employee)
        start = date.today() + timedelta(days=14 + 7 * weeks)
        start += timedelta(days=(0 - start.weekday()) % 7)
        response = self.api('POST', LEAVES, json={
            'leave_type_id': self.annual.id, 'date_from': start.isoformat(), 'date_to': start.isoformat(), 'notes': '',
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    def _decide(self, user, leave_id, action, status=200):
        self._as(user)
        payload = {'expected_state': self._state(leave_id)} if action in ('approve', 'refuse') else {}
        response = self.api('POST', f'{LEAVES}/{leave_id}/{action}', json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def _flags(self, user, leave_id):
        self._as(user)
        response = self.api('GET', f'{LEAVES}/{leave_id}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['can_approve'], response.json()['can_refuse']

    def _bells(self, user, kind):
        self._as(user)
        return [row['leave_id'] for row in self.api('GET', '/api/v1/notifications').json()['items'] if row['kind'] == kind]

    def test_manager_then_hr(self):
        leave_id = self._file()
        self.assertEqual(self._bells(self.boss, FIRST), [leave_id])
        self.assertEqual(self._bells(self.hr, FIRST), [])
        self.assertEqual(self._flags(self.hr, leave_id), (False, True))
        self.assertEqual(self._decide(self.hr, leave_id, 'approve', 403)['code'], 'forbidden')
        self.assertEqual(self._flags(self.boss, leave_id), (True, True))
        first = self._decide(self.boss, leave_id, 'approve')
        self.assertEqual((first['state'], first['can_approve'], first['can_refuse']), ('validate1', False, False))
        self.assertFalse(self.env['hr.leave.allocation'].with_user(self.boss).search([('employee_id', '=', self.staff.id)]))
        self._decide(self.boss, leave_id, 'approve', 403)
        self._decide(self.boss, leave_id, 'refuse', 403)
        self.assertEqual(self._bells(self.hr, FINAL), [leave_id])
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [])
        self.assertEqual(self._flags(self.hr, leave_id), (True, True))
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [leave_id])
        self.assertEqual(self._flags(self.boss, leave_id), (False, False))

    def test_manager_refuses_at_confirm_only(self):
        leave_id = self._file()
        self.assertEqual(self._decide(self.boss, leave_id, 'refuse')['state'], 'refuse')
        self.assertEqual(self._flags(self.boss, leave_id), (False, False))
        self.assertEqual(self._bells(self.employee, 'hr.leave_refused'), [leave_id])

    def test_manager_reads_nothing_wider(self):
        leave_id = self._file()
        stranger = self.env['hr.employee'].search([('user_id', '=', self.stranger.id)])
        other = self.env['hr.leave'].create({
            'employee_id': stranger.id, 'holiday_status_id': self.env.ref('hr_holidays.l10n_sa_leave_type_sick_leave_0').id,
            'request_date_from': date.today() + timedelta(days=20), 'request_date_to': date.today() + timedelta(days=20),
        })
        self._as(self.boss)
        listed = self.api('GET', LEAVES).json()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total']), ([leave_id], 1))
        self.assertEqual(self.api('GET', f'{LEAVES}/{other.id}').status_code, 404)
        self._decide(self.boss, other.id, 'approve', 403)
        self.assertFalse(self.env['hr.leave.allocation'].with_user(self.boss).search([('employee_id', '=', self.staff.id)]))
        self._decide(self.stranger, leave_id, 'approve', 403)
        self.env['hr.leave'].browse(leave_id).action_approve()
        self._as(self.boss)
        self.assertEqual(self.api('GET', LEAVES).json()['total'], 0, 'a request decided by others is not the manager\'s')

    def test_without_a_manager_one_hr_approval_completes_the_leave(self):
        for manager in (self.env['res.users'], self.employee):
            self.staff.leave_manager_id = manager
            leave_id = self._file(weeks=1 if manager else 0)
            for user in (self.hr, self.hr_two):
                self.assertNotIn(leave_id, self._bells(user, FIRST))
                self.assertIn(leave_id, self._bells(user, FINAL))
            self.assertEqual(self._flags(self.hr, leave_id), (True, True))
            self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
            self.assertIn(ALONE, self._chatter(leave_id))
            self.assertIn(leave_id, self._bells(self.employee, 'hr.leave_approved'))

    def test_a_manager_assigned_after_the_request_takes_the_first_step(self):
        self.staff.leave_manager_id = False
        refused, approved = self._file(), self._file(weeks=1)
        self.staff.leave_manager_id = self.boss
        for leave_id in (refused, approved):
            self.assertEqual(self._flags(self.hr, leave_id), (False, True))
            self._decide(self.hr, leave_id, 'approve', 403)
            self.assertEqual(self._state(leave_id), 'confirm')
        self.assertEqual(self._decide(self.hr, refused, 'refuse')['state'], 'refuse')
        self.assertEqual(self._decide(self.boss, approved, 'approve')['state'], 'validate1')
        self.assertEqual(self._decide(self.hr, approved, 'approve')['state'], 'validate')

    def test_a_leave_past_the_first_approval_still_needs_hr(self):
        leave_id = self._file()
        self._decide(self.boss, leave_id, 'approve')
        self.staff.leave_manager_id = False
        self._decide(self.boss, leave_id, 'approve', 403)
        self.assertEqual(self._state(leave_id), 'validate1')
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [])
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
        self.assertNotIn(ALONE, self._chatter(leave_id))

    def test_a_manager_who_is_also_hr_settles_the_leave_with_one_approval(self):
        self.staff.leave_manager_id = self.hr
        leave_id = self._file()
        self.assertEqual(self._approver_bells(self.hr), ([], [leave_id]))
        self.assertEqual(self._approver_bells(self.hr_two), ([], []))
        self.assertEqual(self._flags(self.hr, leave_id), (True, True))
        self.assertEqual(self._flags(self.hr_two, leave_id), (False, True))
        self._decide(self.hr_two, leave_id, 'approve', 403)
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
        leave = self.env['hr.leave'].browse(leave_id)
        self.assertEqual(leave.liwan_manager_decider_id, self.hr)
        self.assertEqual(leave.second_approver_id.user_id, self.hr)
        self.assertEqual(self._chatter(leave_id).count(BOTH), 1)
        self.assertNotIn(ALONE, self._chatter(leave_id))
        self.assertEqual(self._approver_bells(self.hr_two), ([], []))
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [leave_id])

    def test_other_hr_may_refuse_while_a_manager_who_is_also_hr_decides(self):
        self.staff.leave_manager_id = self.hr
        self.assertEqual(self._decide(self.hr_two, self._file(), 'refuse')['state'], 'refuse')

    def test_a_manager_who_lost_the_hr_right_gives_the_first_approval_only(self):
        service, company = self.env['liwan.access.service'], self.env.company
        employee_role = {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': company.id}
        hr_role = {'role_id': self.env.ref('liwan_hr.role_hr_manager').id, 'company_id': company.id}
        service._liwan_replace_assignments(self.boss, [employee_role, hr_role])
        leave_id = self._file()
        self.assertEqual(self._approver_bells(self.boss), ([], [leave_id]))
        service._liwan_replace_assignments(self.boss, [employee_role])
        self.assertEqual(self._decide(self.boss, leave_id, 'approve')['state'], 'validate1')
        self.assertNotIn(BOTH, self._chatter(leave_id))
        self.assertEqual(self._bells(self.hr, FINAL), [leave_id])
        self._decide(self.boss, leave_id, 'approve', 403)
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')

    def _give_custom_role(self, user, keys):
        role = self.env['liwan.access.role'].create({
            'name_ar': 'معتمد إجازات', 'type': 'custom', 'company_id': self.env.company.id,
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': role_id, 'company_id': self.env.company.id}
            for role_id in (self.env.ref('liwan_core.role_employee').id, role.id)
        ])

    def _decide_cold(self, user, leave_id, action, status=200):
        """A decision that reads everything again: a warm cache hides what the caller may not read."""
        self.env.flush_all()
        self.env.invalidate_all()
        return self._decide(user, leave_id, action, status)

    def test_a_manager_who_cannot_settle_for_hr_gives_the_first_approval_only(self):
        """``hr.leave.approve`` alone cannot run the stock approval, which reads the employee's working calendar."""
        self._give_custom_role(self.boss, APPROVE_ONLY)
        approved, refused = self._file(), self._file(weeks=1)
        self.assertCountEqual(self._approver_bells(self.boss)[0], [approved, refused])
        self.assertEqual(self._approver_bells(self.boss)[1], [])
        self.assertEqual(self._flags(self.boss, approved), (True, True))
        self.assertEqual(self._decide_cold(self.boss, approved, 'approve')['state'], 'validate1')
        self.assertNotIn(BOTH, self._chatter(approved))
        self.assertEqual(self._bells(self.hr, FINAL), [approved])
        self.assertEqual(self._bells(self.boss, FINAL), [])
        self.assertEqual(self._flags(self.boss, approved), (False, True))
        self._decide_cold(self.boss, approved, 'approve', 403)
        self.assertEqual(self._decide_cold(self.hr, approved, 'approve')['state'], 'validate')
        self.assertEqual(self._decide_cold(self.boss, refused, 'refuse')['state'], 'refuse')

    def test_an_hr_officer_who_cannot_settle_the_leave_only_refuses(self):
        self._give_custom_role(self.stranger, APPROVE_ONLY)
        self.staff.leave_manager_id = False
        leave_id = self._file()
        self.assertEqual(self._approver_bells(self.stranger), ([], []))
        self.assertEqual(self._approver_bells(self.hr), ([], [leave_id]))
        self.assertEqual(self._flags(self.stranger, leave_id), (False, True))
        self._decide_cold(self.stranger, leave_id, 'approve', 403)
        self.assertEqual(self._decide_cold(self.stranger, leave_id, 'refuse')['state'], 'refuse')

    def test_leave_approval_with_employee_management_settles_the_leave(self):
        self._give_custom_role(self.boss, (*APPROVE_ONLY, 'hr.employees.manage'))
        leave_id = self._file()
        self.assertEqual(self._approver_bells(self.boss), ([], [leave_id]))
        self.assertEqual(self._decide_cold(self.boss, leave_id, 'approve')['state'], 'validate')

    def test_a_manager_named_while_in_hr_counts_as_no_manager_once_out_of_it(self):
        """Stock gives no group of its own to an approver who has it through HR, so leaving HR ends their right to decide."""
        self.staff.leave_manager_id = self.hr
        waiting = self._file()
        self.env['liwan.access.service']._liwan_replace_assignments(self.hr, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
        ])
        self.assertFalse(self.hr.has_group('hr_holidays.group_hr_holidays_responsible'))
        filed_after = self._file(weeks=1)
        self.assertEqual(self._approver_bells(self.hr_two), ([], [filed_after]))
        self.assertNotIn(filed_after, self._bells(self.hr, FIRST) + self._bells(self.hr, FINAL))
        for leave_id in (waiting, filed_after):
            leave = self.env['hr.leave'].browse(leave_id)
            for user in (self.employee, self.hr_two):
                self.assertFalse(leave.with_user(user)._liwan_direct_manager())
            for action in ('approve', 'refuse'):
                self._decide(self.hr, leave_id, action, 403)
            self.assertEqual(self._flags(self.hr_two, leave_id), (True, True))
            self.assertEqual(self._decide(self.hr_two, leave_id, 'approve')['state'], 'validate')
            self.assertIn(ALONE, self._chatter(leave_id))

    def test_a_named_manager_is_eligible_whoever_asks(self):
        leave = self.env['hr.leave'].browse(self._file())
        for user in (self.employee, self.boss, self.hr):
            self.assertEqual(leave.with_user(user)._liwan_direct_manager(), self.boss)

    def test_hr_only_and_the_mode_switch(self):
        waiting, started = self._file(), self._file(weeks=1)
        self._decide(self.boss, started, 'approve')
        self._set_mode('hr_only')
        self._as(self.boss)
        self.assertEqual(self.api('GET', f'{LEAVES}/{waiting}').status_code, 404)
        self._decide(self.boss, waiting, 'approve', 403)
        self._decide(self.boss, waiting, 'refuse', 403)
        self.assertEqual(self._decide(self.hr, started, 'approve')['state'], 'validate')
        self.assertEqual(self._decide(self.hr, waiting, 'approve')['state'], 'validate')
        later = self._file(weeks=2)
        self.assertNotIn(later, self._bells(self.boss, FIRST))
        self._set_mode('manager_then_hr')
        self._decide(self.hr, later, 'approve', 403)
        self.assertEqual(self._decide(self.boss, later, 'approve')['state'], 'validate1')

    # --- independent tests of the approved design ---

    SETTINGS = '/api/v1/hr/leave/settings'

    def _state(self, leave_id):
        leave = self.env['hr.leave'].browse(leave_id)
        leave.invalidate_recordset()
        return leave.state

    def _chatter(self, leave_id):
        return ' '.join(self.env['hr.leave'].browse(leave_id).message_ids.mapped('body'))

    def _read(self, user, leave_id):
        self._as(user)
        return self.api('GET', f'{LEAVES}/{leave_id}').status_code

    def _listed(self, user, query=''):
        self._as(user)
        response = self.api('GET', f'{LEAVES}{query}')
        self.assertEqual(response.status_code, 200, response.text)
        return [item['id'] for item in response.json()['items']]

    def _approver_bells(self, user):
        return (self._bells(user, FIRST), self._bells(user, FINAL))

    def _patch_mode(self, mode):
        self._as(self.hr)
        current = self.api('GET', self.SETTINGS).json()
        response = self.api('PATCH', self.SETTINGS, json={
            'cancellation_policy': current['cancellation_policy'], 'approval_mode': mode, 'revision': current['revision'],
        })
        self.assertEqual((response.status_code, response.json().get('approval_mode')), (200, mode), response.text)

    def _other_company_employee(self, manager):
        company = self.env['res.company'].create({'name': 'LAM Other', 'country_id': self.env.ref('base.sa').id})
        employee = self.env['hr.employee'].with_company(company).create({'name': 'Elsewhere', 'company_id': company.id})
        employee.leave_manager_id = manager
        leave = self.env['hr.leave'].with_company(company).create({
            'employee_id': employee.id, 'holiday_status_id': self.env.ref('hr_holidays.l10n_sa_leave_type_sick_leave_0').id,
            'request_date_from': date.today() + timedelta(days=30), 'request_date_to': date.today() + timedelta(days=30),
        })
        return company, leave

    def test_the_default_mode_without_a_settings_row(self):
        self.assertFalse(self.env['liwan.hr.leave.settings'].search([('company_id', '=', self.env.company.id)]))
        self._as(self.hr)
        self.assertEqual(self.api('GET', self.SETTINGS).json()['approval_mode'], 'manager_then_hr')
        leave_id = self._file()
        self._decide(self.hr, leave_id, 'approve', 403)
        self.assertEqual(self._state(leave_id), 'confirm')
        self.assertEqual(self._decide(self.boss, leave_id, 'approve')['state'], 'validate1')

    def test_hr_only_end_to_end(self):
        self._patch_mode('hr_only')
        first, second = self._file(), self._file(weeks=1)
        self.assertEqual(self._approver_bells(self.boss), ([], []))
        for user in (self.hr, self.hr_two):
            self.assertEqual(self._bells(user, FIRST), [])
            self.assertCountEqual(self._bells(user, FINAL), [first, second])
        self.assertEqual(self._listed(self.boss), [])
        for action in ('approve', 'refuse'):
            self._decide(self.boss, first, action, 403)
        self.assertEqual(self._flags(self.hr, first), (True, True))
        self.assertEqual(self._decide(self.hr, first, 'approve')['state'], 'validate')
        self.assertNotIn(ALONE, self._chatter(first), 'the mode, not a missing manager, leaves HR alone')
        self.assertEqual(self._decide(self.hr, second, 'refuse')['state'], 'refuse')
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [first])
        self.assertEqual(self._bells(self.employee, 'hr.leave_refused'), [second])
        self.assertEqual(self._decide(self.hr, first, 'refuse')['state'], 'refuse')

    def test_the_mode_switch_through_the_settings_route(self):
        started = self._file()
        self._decide(self.boss, started, 'approve')
        self._patch_mode('hr_only')
        self.assertEqual(self._state(started), 'validate1', 'the switch rewrites no data')
        self.assertEqual(self._decide(self.hr, started, 'approve')['state'], 'validate')
        waiting = self._file(weeks=1)
        self._patch_mode('manager_then_hr')
        self.assertEqual(self._state(waiting), 'confirm')
        self._decide(self.hr, waiting, 'approve', 403)
        self.assertEqual(self._decide(self.boss, waiting, 'approve')['state'], 'validate1')
        self.assertEqual(self._decide(self.hr, waiting, 'approve')['state'], 'validate')

    def test_hr_refuses_at_every_state_and_the_manager_only_at_confirm(self):
        at_confirm, at_validate1, at_validate = self._file(), self._file(weeks=1), self._file(weeks=2)
        self._decide(self.boss, at_validate1, 'approve')
        self._decide(self.boss, at_validate, 'approve')
        self._decide(self.hr, at_validate, 'approve')
        for leave_id, state in ((at_validate1, 'validate1'), (at_validate, 'validate')):
            self._decide(self.boss, leave_id, 'approve', 422 if state == 'validate' else 403)
            self._decide(self.boss, leave_id, 'refuse', 403)
            self.assertEqual(self._state(leave_id), state)
        for leave_id in (at_confirm, at_validate1, at_validate):
            self.assertEqual(self._decide(self.hr, leave_id, 'refuse')['state'], 'refuse')

    def test_the_manager_can_neither_cancel_nor_withdraw(self):
        waiting, decided = self._file(), self._file(weeks=1)
        self._decide(self.boss, decided, 'approve')
        for leave_id, state in ((waiting, 'confirm'), (decided, 'validate1')):
            self._decide(self.boss, leave_id, 'cancel', 403)
            self.assertEqual(self._state(leave_id), state)
        self._decide(self.boss, decided, 'cancellation/approve', 403)

    def test_the_manager_reads_only_what_waits_for_them_or_what_they_decided(self):
        refused_by_hr, approved_by_hr, mine = self._file(), self._file(weeks=1), self._file(weeks=2)
        self._decide(self.hr, refused_by_hr, 'refuse')
        self._set_mode('hr_only')
        self._decide(self.hr, approved_by_hr, 'approve')
        self._set_mode('manager_then_hr')
        self._decide(self.boss, mine, 'refuse')
        self.assertEqual(self._listed(self.boss), [mine])
        self.assertEqual(self._listed(self.boss, '?state=validate'), [])
        self.assertEqual(self._listed(self.boss, f'?employee_id={self.staff.id}'), [mine])
        for leave_id, status in ((refused_by_hr, 404), (approved_by_hr, 404), (mine, 200)):
            self.assertEqual(self._read(self.boss, leave_id), status)

    def test_the_read_follows_the_manager_relationship(self):
        decided, waiting = self._file(), self._file(weeks=1)
        self._decide(self.boss, decided, 'approve')
        self.assertEqual(self._read(self.boss, decided), 200)
        self.staff.leave_manager_id = self.stranger
        self.assertEqual(self._listed(self.boss), [])
        for leave_id in (decided, waiting):
            self.assertEqual(self._read(self.boss, leave_id), 404)
        for action in ('approve', 'refuse'):
            self._decide(self.boss, waiting, action, 403)
        self.assertEqual(self._read(self.stranger, decided), 404, 'the new manager decided nothing there')
        self.assertEqual(self._decide(self.stranger, waiting, 'approve')['state'], 'validate1')

    def test_the_manager_reads_no_allocation_through_any_route_after_approving(self):
        leave_id = self._file()
        allocation = self.env['hr.leave.allocation'].search([('employee_id', '=', self.staff.id)], limit=1)
        self._decide(self.boss, leave_id, 'approve')
        self._as(self.boss)
        for path in ('/api/v1/hr/leave/allocations', f'/api/v1/hr/leave/allocations?employee_id={self.staff.id}',
                     f'/api/v1/hr/leave/allocations/{allocation.id}', f'/api/v1/hr/leave/balances?employee_id={self.staff.id}'):
            response = self.api('GET', path)
            self.assertEqual(response.status_code, 403, f'{path}: {response.text}')
        self.assertFalse(self.env['hr.leave.allocation'].with_user(self.boss).search([('employee_id', '=', self.staff.id)]))

    def test_a_manager_without_leave_read_gets_nothing(self):
        leave_id = self._file()
        self.env['liwan.access.service']._liwan_replace_assignments(self.boss, [])
        self._as(self.boss)
        self.assertEqual(self.api('GET', LEAVES).status_code, 403)
        self.assertEqual(self.api('GET', f'{LEAVES}/{leave_id}').status_code, 403)
        for action in ('approve', 'refuse'):
            self._decide(self.boss, leave_id, action, 403)
        self.assertEqual(self._state(leave_id), 'confirm')
        self.assertFalse(self.env['hr.leave'].with_user(self.boss).search([('id', '=', leave_id)]))

    def test_a_manager_who_cannot_read_leave_counts_as_no_manager(self):
        # The same resolver as the process path, which skips such a manager; otherwise nobody can approve.
        self.env['liwan.access.service']._liwan_replace_assignments(self.boss, [])
        leave_id = self._file()
        self.assertEqual(self._bells(self.hr, FINAL), [leave_id])
        self.assertEqual(self._flags(self.hr, leave_id), (True, True))
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')

    def test_the_manager_keeps_the_right_after_a_role_change(self):
        leave_id = self._file()
        self.env['liwan.access.service']._liwan_replace_assignments(self.boss, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
        ])
        self.assertEqual(self._flags(self.boss, leave_id), (True, True))
        self.assertEqual(self._decide(self.boss, leave_id, 'approve')['state'], 'validate1')

    def test_an_inactive_manager_counts_as_no_manager(self):
        self.boss.active = False
        leave_id = self._file()
        self.assertEqual(self._bells(self.hr, FINAL), [leave_id])
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
        self.assertIn(ALONE, self._chatter(leave_id))

    def test_a_manager_outside_the_company_counts_as_no_manager(self):
        company = self.env['res.company'].create({'name': 'LAM Away'})
        outsider = new_test_user(
            self.env, login='lam_away', password='lam_away_pass_123', name='lam_away', groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[(6, 0, [company.id])],
        )
        self.env['liwan.access.service'].with_company(company)._liwan_replace_assignments(outsider, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': company.id},
        ])
        self.staff.leave_manager_id = outsider
        leave_id = self._file()
        self.assertEqual(self._bells(self.hr, FINAL), [leave_id])
        self._as(outsider)
        for action in ('approve', 'refuse'):
            response = self.api('POST', f'{LEAVES}/{leave_id}/{action}', json={'expected_state': 'confirm'})
            self.assertIn(response.status_code, (403, 404), response.text)
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')

    def test_the_manager_of_another_companys_employee_gets_nothing(self):
        _company, leave = self._other_company_employee(self.boss)
        self.assertEqual(self._listed(self.boss), [])
        self.assertEqual(self._read(self.boss, leave.id), 404)
        for action in ('approve', 'refuse'):
            self._decide(self.boss, leave.id, action, 403)
        self.assertFalse(self.env['hr.leave'].with_user(self.boss).search([('id', '=', leave.id)]))
        self.assertEqual(self._state(leave.id), 'confirm')

    def test_nobody_decides_their_own_request(self):
        self.env['hr.employee'].create({'name': 'Boss', 'user_id': self.boss.id, 'company_id': self.env.company.id})
        sick = self.env.ref('hr_holidays.l10n_sa_leave_type_sick_leave_0')
        start = date.today() + timedelta(days=40)
        start += timedelta(days=(0 - start.weekday()) % 7)
        for user in (self.boss, self.hr):
            employee = self.env['hr.employee'].search([('user_id', '=', user.id), ('company_id', '=', self.env.company.id)])
            employee.leave_manager_id = user
            self._as(user)
            response = self.api('POST', LEAVES, json={
                'leave_type_id': sick.id, 'date_from': start.isoformat(), 'date_to': start.isoformat(), 'notes': '',
            })
            self.assertEqual(response.status_code, 201, response.text)
            leave_id = response.json()['id']
            self.assertEqual((response.json()['can_approve'], response.json()['can_refuse']), (False, False))
            for bells in self._approver_bells(user):
                self.assertNotIn(leave_id, bells)
            for mode in ('manager_then_hr', 'hr_only'):
                self._set_mode(mode)
                for action in ('approve', 'refuse'):
                    self._decide(user, leave_id, action, 403)
            self._set_mode('manager_then_hr')
            self.assertEqual(self._state(leave_id), 'confirm')
        # The HR officer's own request at its second approval (the last one filed above).
        employee.leave_manager_id = self.boss
        self.assertEqual(self._decide(self.boss, leave_id, 'approve')['state'], 'validate1')
        for action in ('approve', 'refuse'):
            self._decide(self.hr, leave_id, action, 403)
        self.assertEqual(self._state(leave_id), 'validate1')

    def test_the_one_approval_of_a_manager_who_is_also_hr_is_logged_once(self):
        self.staff.leave_manager_id = self.hr
        leave_id = self._file()
        self.assertEqual(self._decide(self.hr, leave_id, 'approve')['state'], 'validate')
        leave = self.env['hr.leave'].browse(leave_id)
        leave.invalidate_recordset()
        logged = leave.message_ids.filtered(
            lambda message: message.author_id == self.hr.partner_id and 'state' in message.tracking_value_ids.field_id.mapped('name'),
        )
        self.assertEqual(len(logged), 1)

    def test_the_manager_approves_a_type_without_allocation(self):
        sick = self.env.ref('hr_holidays.l10n_sa_leave_type_sick_leave_0')
        sick.leave_validation_type = 'both'
        leave = self.env['hr.leave'].create({
            'employee_id': self.staff.id, 'holiday_status_id': sick.id,
            'request_date_from': date.today() + timedelta(days=50), 'request_date_to': date.today() + timedelta(days=50),
        })
        self.assertEqual(self._decide(self.boss, leave.id, 'approve')['state'], 'validate1')

    def test_the_first_approval_respects_the_balance(self):
        leave_id = self._file()
        allocation = self.env['hr.leave.allocation'].search([('employee_id', '=', self.staff.id)])
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_leave_allocation SET state = 'refuse' WHERE id IN %s", [tuple(allocation.ids)])
        self.env.invalidate_all()
        self._as(self.boss)
        response = self.api('POST', f'{LEAVES}/{leave_id}/approve', json={'expected_state': 'confirm'})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self._state(leave_id), 'confirm')
        self.assertEqual(self._bells(self.hr, FINAL), [])

    def test_no_bell_reaches_the_actor_or_the_employee(self):
        self._as(self.hr)
        self.staff.leave_manager_id = False
        start = date.today() + timedelta(days=42)
        start += timedelta(days=(0 - start.weekday()) % 7)
        response = self.api('POST', LEAVES, json={
            'employee_id': self.staff.id, 'leave_type_id': self.annual.id,
            'date_from': start.isoformat(), 'date_to': start.isoformat(), 'notes': '',
        })
        self.assertEqual(response.status_code, 201, response.text)
        leave_id = response.json()['id']
        self.assertEqual(self._approver_bells(self.hr), ([], []))
        self.assertEqual(self._approver_bells(self.hr_two), ([], [leave_id]))
        self.assertEqual(self._approver_bells(self.employee), ([], []))
        self.assertEqual(self._approver_bells(self.stranger), ([], []))
        self._decide(self.hr_two, leave_id, 'approve')
        self.assertEqual(self._approver_bells(self.hr_two), ([], [leave_id]))
        self.assertEqual(self._approver_bells(self.hr), ([], []))
        self.assertEqual(self._approver_bells(self.employee), ([], []))
        self.assertEqual(self._bells(self.employee, 'hr.leave_approved'), [leave_id])

    def test_the_settings_route_refuses_a_member_without_the_capability(self):
        nobody = self._user('lam_nobody', [])
        for user in (self.boss, self.employee, nobody):
            self._as(user)
            self.assertEqual(self.api('GET', self.SETTINGS).status_code, 403, user.login)
            response = self.api('PATCH', self.SETTINGS, json={
                'cancellation_policy': 'manager_approval', 'approval_mode': 'hr_only', 'revision': 0,
            })
            self.assertEqual(response.status_code, 403, response.text)
        self.assertFalse(self.env['liwan.hr.leave.settings'].search([('company_id', '=', self.env.company.id)]))

    def test_the_settings_route_validates_and_keeps_the_mode(self):
        self._patch_mode('hr_only')
        response = self.api('PATCH', self.SETTINGS, json={'cancellation_policy': 'manager_only', 'revision': 1})
        self.assertEqual((response.status_code, response.json()['approval_mode']), (200, 'hr_only'), response.text)
        response = self.api('PATCH', self.SETTINGS, json={
            'cancellation_policy': 'manager_only', 'approval_mode': 'manager_only', 'revision': 2,
        })
        self.assertEqual((response.status_code, response.json()['field']), (422, 'approval_mode'), response.text)

    def test_a_repeated_or_stale_decision_is_refused(self):
        self.staff.leave_manager_id = self.hr
        leave_id = self._file()
        self._as(self.hr)
        for action in ('approve', 'refuse'):
            for payload in ({}, {'expected_state': None}, {'expected_state': 'refuse'}, {'expected_state': ['confirm']}):
                response = self.api('POST', f'{LEAVES}/{leave_id}/{action}', json=payload)
                self.assertEqual((response.status_code, response.json().get('field')), (422, 'expected_state'), response.text)
        stale = {'expected_state': 'confirm'}
        self.assertEqual(self.api('POST', f'{LEAVES}/{leave_id}/approve', json=stale).json()['state'], 'validate')
        for action in ('approve', 'refuse'):
            response = self.api('POST', f'{LEAVES}/{leave_id}/{action}', json=stale)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), response.text)
            self.assertEqual(self._state(leave_id), 'validate')


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveDecisionRace(TransactionCase):
    """Two transactions decide one request: real cursors, so the fixture is committed and removed."""

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.company.ids})

    def _committed_leave(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'Committed fixtures require an isolated scratch database.')
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            employee = env['hr.employee'].create({'name': 'Decision race', 'company_id': self.env.company.id})
            kind = env['hr.leave.type'].create({'name': 'Decision race', 'requires_allocation': False, 'company_id': self.env.company.id})
            day = date.today() + timedelta(days=60)
            day += timedelta(days=(0 - day.weekday()) % 7)
            leave = env['hr.leave'].create({
                'employee_id': employee.id, 'holiday_status_id': kind.id, 'request_date_from': day, 'request_date_to': day,
            })
            cursor.commit()
            ids = leave.id, employee.id, kind.id
        self.addCleanup(self._remove, *ids)
        return ids[0]

    def _remove(self, leave_id, employee_id, kind_id):
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            leave = env['hr.leave'].browse(leave_id)
            leave.action_refuse()
            leave.unlink()
            env['hr.employee'].browse(employee_id).unlink()
            env['hr.leave.type'].browse(kind_id).unlink()
            cursor.commit()

    def _assert_conflict(self, leave):
        with self.assertRaises(ApiError) as error:
            leave._liwan_claim_decision('confirm')
        self.assertEqual((error.exception.status, error.exception.code), (409, 'conflict'))

    def test_a_concurrent_repeat_gives_no_second_approval(self):
        leave_id = self._committed_leave()
        with self.registry.cursor() as second:
            repeated = self._env(second)['hr.leave'].browse(leave_id)
            self.assertEqual(repeated.state, 'confirm')
            with self.registry.cursor() as first:
                leave = self._env(first)['hr.leave'].browse(leave_id)
                leave._liwan_claim_decision('confirm')
                leave.action_approve(check_state=False)
                leave.flush_recordset()
                # The first decision still holds the row.
                self._assert_conflict(repeated)
                first.commit()
            # Committed after this transaction's snapshot: Odoo replays the request on this failure.
            self.assertTrue(issubclass(SerializationFailure, REPLAYED_BY_ODOO))
            with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                repeated._liwan_claim_decision('confirm')
            second.rollback()
        with self.registry.cursor() as replay:
            leave = self._env(replay)['hr.leave'].browse(leave_id)
            self._assert_conflict(leave)
            self.assertEqual(leave.state, 'validate1')


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalModePerCompany(WorkingCompanyCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_hr_feature(cls, 'hr.enabled')
        cls.manager = cls._member('lam_two', cls.branch_a, [cls.branch_a, cls.branch_b],
                                  {cls.branch_a: cls.employee_role, cls.branch_b: cls.employee_role})
        cls.kind = cls.env['hr.leave.type'].create({
            'name': 'Two companies', 'company_id': False, 'country_id': False, 'requires_allocation': False,
        })
        cls.leave_a, cls.leave_b = cls._report_leave(cls.branch_a), cls._report_leave(cls.branch_b)
        cls.settings_b = cls.env['liwan.hr.leave.settings'].create({'company_id': cls.branch_b.id, 'approval_mode': 'hr_only'})

    @classmethod
    def _report_leave(cls, company):
        """A leave, outside the approval workflow, of a direct report of the manager in ``company``."""
        employee = cls.env['hr.employee'].with_company(company).create({'name': f'Report {company.name}', 'company_id': company.id})
        employee.leave_manager_id = cls.manager
        day = date.today() + timedelta(days=30)
        day += timedelta(days=(0 - day.weekday()) % 7)
        return cls.env['hr.leave'].with_company(company).create({
            'employee_id': employee.id, 'holiday_status_id': cls.kind.id, 'request_date_from': day, 'request_date_to': day,
        })

    def _assert_reads(self, *leaves):
        response = self.api('GET', LEAVES)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({item['id'] for item in response.json()['items']}, {leave.id for leave in leaves})
        for leave in (self.leave_a, self.leave_b):
            self.assertEqual(self.api('GET', f'{LEAVES}/{leave.id}').status_code, 200 if leave in leaves else 404)

    def _decide(self, leave, action, status):
        response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': 'confirm'})
        self.assertEqual(response.status_code, status, response.text)
        leave.invalidate_recordset()
        return leave.state

    def test_the_manager_decides_only_in_the_working_company_under_its_mode(self):
        self.sign_in('lam_two')
        self._assert_reads(self.leave_a)
        for action in ('approve', 'refuse'):
            self.assertEqual(self._decide(self.leave_b, action, 403), 'confirm')
        self.assertEqual(self.switch(self.branch_b).status_code, 200)
        self._assert_reads()
        for leave in (self.leave_a, self.leave_b):
            for action in ('approve', 'refuse'):
                self.assertEqual(self._decide(leave, action, 403), 'confirm')
        self.settings_b.approval_mode = 'manager_then_hr'
        self._assert_reads(self.leave_b)
        self.assertEqual(self._decide(self.leave_a, 'approve', 403), 'confirm')
        self.assertEqual(self._decide(self.leave_b, 'approve', 200), 'validate1')
        self.assertEqual(self.switch(self.branch_a).status_code, 200)
        self._assert_reads(self.leave_a)
        self.assertEqual(self._decide(self.leave_a, 'approve', 200), 'validate1')


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalInheritedBranch(CompanyIsolationCase):
    """A branch whose HR sits at the head office: P1 inherits the HR role ``iso_user`` holds in P alone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        use_hr_decision_path(cls)
        set_hr_feature(cls, 'hr.enabled')
        cls.hr_role = cls.env.ref('liwan_hr.role_hr_manager')
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.iso_user.id, 'company_id': cls.company_p.id, 'role_id': cls.hr_role.id,
        })
        cls.company_p.liwan_branch_access_mode = 'inherited'
        cls.rule = cls.env['liwan.access.branch.rule'].create({
            'company_id': cls.company_p.id, 'branch_id': cls.company_p1.id,
            'inherit': True, 'role_ids': [Command.set(cls.hr_role.ids)],
        })
        cls.kind = cls.env['hr.leave.type'].create({
            'name': 'Branch leave', 'company_id': False, 'country_id': False, 'requires_allocation': False,
        })
        cls.member = new_test_user(
            cls.env, login='lab_member', password='lab_member_pass_123', name='lab_member', groups='liwan_core.group_employee',
            company_id=cls.company_p1.id, company_ids=[Command.set(cls.company_p1.ids)],
        )
        cls.env['liwan.access.service'].with_company(cls.company_p1)._liwan_replace_assignments(cls.member, [
            {'role_id': cls.env.ref('liwan_core.role_employee').id, 'company_id': cls.company_p1.id},
        ])
        cls.staff = cls.env['hr.employee'].with_company(cls.company_p1).create({
            'name': 'Branch member', 'user_id': cls.member.id, 'company_id': cls.company_p1.id,
        })

    def _file(self, weeks=0):
        self.authenticate('lab_member', 'lab_member_pass_123')
        day = date.today() + timedelta(days=30 + 7 * weeks)
        day += timedelta(days=(0 - day.weekday()) % 7)
        response = self.api('POST', LEAVES, json={
            'leave_type_id': self.kind.id, 'date_from': day.isoformat(), 'date_to': day.isoformat(), 'notes': '',
        })
        self.assertEqual(response.status_code, 201, response.text)
        return self.env['hr.leave'].browse(response.json()['id'])

    def _told(self, leave):
        messages = self.env['mail.message'].search([
            ('model', '=', 'hr.leave'), ('res_id', '=', leave.id), ('liwan_notification_kind', 'in', (FIRST, FINAL)),
        ])
        return messages.mapped('liwan_notification_kind'), messages.partner_ids

    def _approve(self, leave, status=200):
        self.env.flush_all()
        self.env.invalidate_all()
        response = self.api('POST', f'{LEAVES}/{leave.id}/approve', json={'expected_state': leave.state})
        self.assertEqual(response.status_code, status, response.text)
        leave.invalidate_recordset()
        return leave.state

    def test_only_a_role_in_the_branch_itself_is_asked_to_approve(self):
        self.assertEqual(self._told(self._file()), ([], self.env['res.partner']))
        self.env['liwan.access.assignment'].create({
            'user_id': self.iso_user.id, 'company_id': self.company_p1.id, 'role_id': self.hr_role.id,
        })
        self.assertEqual(self._told(self._file(weeks=2)), ([FINAL], self.iso_user.partner_id))

    def test_the_hr_right_is_the_same_whoever_asks_and_wherever_they_work(self):
        leave = self._file()
        for user, companies in (
            (self.member, self.company_p1), (self.iso_user, self.company_p | self.company_p1),
            (self.iso_user, self.company_p1), (self.env.user, self.env.company),
        ):
            asked = leave.with_user(user).with_context(allowed_company_ids=companies.ids)
            self.assertTrue(asked._liwan_is_hr_approver(self.iso_user))
            self.assertTrue(asked._liwan_completes_approval(self.iso_user, self.company_p1))
            self.assertFalse(asked._liwan_is_hr_approver(self.member))

    def test_a_branch_manager_with_the_head_office_hr_role_settles_it_in_the_branch(self):
        self.staff.leave_manager_id = self.iso_user
        leave = self._file()
        self.assertEqual(self._told(leave), ([FINAL], self.iso_user.partner_id))
        self.env_in(self.company_p1)
        self.assertEqual(self._approve(leave), 'validate')


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalModeGoverned(LeaveApprovalCase):

    def test_a_governed_request_asks_its_own_stages_and_stays_governed_in_hr_only(self):
        self.env['liwan.hr.leave.settings'].create({'company_id': self.env.company.id, 'approval_mode': 'hr_only'})
        leave = self.file_leave()
        self.assertTrue(leave.liwan_approval_request_ids)
        asked = self.env['mail.message'].search([
            ('model', '=', 'hr.leave'), ('res_id', '=', leave.id), ('liwan_notification_kind', 'in', (FIRST, FINAL)),
        ])
        self.assertEqual((asked.mapped('liwan_notification_kind'), asked.partner_ids), ([FIRST], self.manager_user.partner_id))
        for user, status in ((self.manager_user, 403), (self.officer, 409)):
            self.login_as(user)
            for action in ('approve', 'refuse'):
                response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': 'confirm'})
                self.assertEqual(response.status_code, status, response.text)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'confirm')

    def test_a_manager_who_cannot_see_the_workflow_request_does_not_bypass_it(self):
        leave = self.file_leave()
        self.staff.leave_manager_id = self.bystander
        as_manager = leave.with_user(self.bystander)
        self.assertFalse(self.env['liwan.operation.request'].with_user(self.bystander).search([('hr_leave_id', '=', leave.id)]))
        self.assertFalse(as_manager.search([('id', '=', leave.id)]))
        self.login_as(self.bystander)
        for action in ('approve', 'refuse'):
            response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': 'confirm'})
            self.assertEqual(response.status_code, 403, response.text)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'confirm')
