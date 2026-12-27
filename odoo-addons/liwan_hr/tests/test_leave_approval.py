# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .leave_approval_case import (
    APPROVE_ONLY,
    LEAVES,
    PROCESS,
    STAGE_MANAGER,
    STAGE_OFFICERS,
    LeaveApprovalCase,
    next_monday,
)
from odoo.addons.liwan_approval_service.models.operation_request import (
    OperationExecutionError,
)
from odoo.addons.liwan_hr.hooks import post_init_hook
from odoo.addons.liwan_hr.models.leave_approval_constants import APPROVER, OFFICERS


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApproval(LeaveApprovalCase):

    def test_install_seeds_the_manager_then_hr_stages(self):
        process = self.process
        self.assertEqual((process.state, process.purpose, process.execution_kind), ('published', 'employee', 'hr_leave'))
        self.assertEqual([step.reviewer_resolver for step in process.step_ids.sorted('sequence')], [APPROVER, OFFICERS])
        self.assertEqual(process.stage_approval_mode, 'single')
        self.annual._write({'leave_validation_type': 'hr'})
        self.annual.invalidate_recordset()
        post_init_hook(self.env)
        self.assertEqual(self.annual.leave_validation_type, 'both')
        self.assertEqual(self.process, process, 'the hook seeds a process only for a company that has none')

    def _late_type(self, **vals):
        return self.env['hr.leave.type'].create({'name': 'Late type', **vals})

    def test_a_type_created_after_install_keeps_the_stage_one_refusal(self):
        late = self._late_type()
        self.assertEqual(late.leave_validation_type, 'both')
        self.assertEqual(self._late_type(leave_validation_type='manager').leave_validation_type, 'both')
        late.leave_validation_type = 'hr'
        self.assertEqual(late.leave_validation_type, 'both')
        self.env['hr.leave.allocation'].create({
            'employee_id': self.staff.id, 'holiday_status_id': late.id, 'number_of_days': 10,
            'date_from': date.today().replace(month=1, day=1),
        }).action_approve()
        leave = self.file_leave(leave_type_id=late.id)
        self.reject(self.approval_request(leave), self.manager_user, 'Busy week')
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'refuse')

    def test_types_without_validation_stay_as_they_are(self):
        free = self._late_type(leave_validation_type='no_validation')
        self.assertEqual(free.leave_validation_type, 'no_validation')
        free.leave_validation_type = 'both'
        self.assertEqual(free.leave_validation_type, 'both')

    def test_manager_then_officer_validate_the_leave(self):
        leave = self.file_leave()
        record = self.approval_request(leave)
        self.assertEqual((leave.state, record.state, record.execution_kind), ('confirm', 'pending', 'hr_leave'))
        self.assertEqual(record.stage_snapshot[0]['reviewer_ids'], [self.manager_user.id])
        self.assertEqual(sorted(record.stage_snapshot[1]['reviewer_ids']), sorted([self.officer.id, self.officer_two.id]))
        self.assertEqual(record.name, f'Leave request: Sara, {leave.request_date_from} - {leave.request_date_to}')
        self.assertFalse(record.description)
        self.approve(record, self.manager_user)
        leave.invalidate_recordset()
        self.assertEqual((leave.state, record.state), ('confirm', 'pending'))
        self.approve(record, self.officer)
        leave.invalidate_recordset()
        record.invalidate_recordset()
        self.assertEqual((leave.state, record.state), ('validate', 'done'))

    def test_the_settings_button_creates_a_one_approval_process(self):
        self.archive_process()
        self.login_as(self.officer)
        response = self.api('POST', f'{PROCESS}/default', json={})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual((self.process.state, self.process.stage_approval_mode), ('published', 'single'))

    def _approve_cold(self, record, user):
        """One approval by ``user`` that reads everything again, as a request of its own does."""
        self.env.flush_all()
        self.env.invalidate_all()
        self.approve(record, user)
        self.env.invalidate_all()
        return record.hr_leave_id.state, record.state

    def test_a_manager_who_is_also_hr_settles_the_leave_with_one_approval(self):
        self.staff.leave_manager_id = self.officer
        record = self.approval_request(self.file_leave())
        self.assertEqual(record.stage_snapshot[0]['reviewer_ids'], [self.officer.id])
        self.assertEqual(self._approve_cold(record, self.officer), ('validate', 'done'))
        self.assertEqual(record.execution_count, 1)

    def test_the_editor_can_ask_the_same_person_for_both_stages(self):
        self.staff.leave_manager_id = self.officer
        self.login_as(self.officer)
        response = self.api('PATCH', f'{PROCESS}/editor', json={
            'process_id': self.process.id, 'revision': self.process.revision, 'name': 'Two stages',
            'steps': [STAGE_MANAGER, STAGE_OFFICERS], 'stage_approval_mode': 'per_stage',
        })
        self.assertEqual((response.status_code, response.json().get('stage_approval_mode')), (200, 'per_stage'), response.text)
        record = self.approval_request(self.file_leave())
        self.assertEqual(self._approve_cold(record, self.officer), ('confirm', 'pending'))
        self.assertEqual(self._approve_cold(record, self.officer), ('validate', 'done'))

    def test_a_manager_who_cannot_settle_for_hr_gives_the_first_approval_only(self):
        """``hr.leave.approve`` alone cannot run the stock approval, which reads the employee's calendar."""
        partial = self.custom_user('lao_partial', APPROVE_ONLY)
        self.staff.leave_manager_id = partial
        record = self.approval_request(self.file_leave())
        self.assertEqual(record.stage_approval_mode, 'single')
        for stage in record.stage_snapshot:
            self.assertIn(partial.id, stage['reviewer_ids'])
        self.assertEqual(self._approve_cold(record, partial), ('confirm', 'pending'))
        with self.assertRaises(OperationExecutionError):
            self.approve(record, partial)
        self.assertEqual(self._approve_cold(record, self.officer), ('validate', 'done'))
        refused = self.approval_request(self.file_leave(weeks=2))
        self.approve(refused, partial)
        self.reject(refused, partial)
        self.env.invalidate_all()
        self.assertEqual((refused.hr_leave_id.state, refused.state), ('refuse', 'rejected'))

    def test_manager_refusal_refuses_the_leave_with_the_comment(self):
        leave = self.file_leave()
        record = self.approval_request(leave)
        self.reject(record, self.manager_user, 'Busy week')
        leave.invalidate_recordset()
        self.assertEqual((leave.state, record.state), ('refuse', 'rejected'))
        self.assertIn('Busy week', ' '.join(str(body) for body in leave.message_ids.mapped('body')))

    def test_a_manager_without_hr_rights_reads_only_the_leave_awaiting_their_decision(self):
        mine = self.file_leave()
        theirs = self.env['hr.leave'].create({
            'employee_id': self.bystander_employee.id, 'holiday_status_id': self.unbalanced.id,
            'request_date_from': mine.request_date_from, 'request_date_to': mine.request_date_to,
        })
        as_manager = self.env['hr.leave'].with_user(self.manager_user)
        self.assertEqual(as_manager.search([('id', 'in', (mine | theirs).ids)]), mine)
        self.reject(self.approval_request(mine), self.manager_user)
        self.assertFalse(as_manager.search([('id', 'in', (mine | theirs).ids)]))

    def test_a_leave_changed_elsewhere_fails_as_stale_and_rolls_back(self):
        leave = self.file_leave()
        record = self.approval_request(leave)
        self.approve(record, self.manager_user)
        leave.write({'notes': 'Changed by someone else'})
        with self.assertRaises(OperationExecutionError):
            self.approve(record, self.officer)
        record.invalidate_recordset()
        leave.invalidate_recordset()
        self.assertEqual((record.state, record.execution_count, leave.state), ('pending', 0, 'confirm'))

    def test_a_stale_leave_cannot_be_refused_either(self):
        leave = self.file_leave()
        leave.write({'notes': 'Changed by someone else'})
        with self.assertRaises(OperationExecutionError):
            self.reject(self.approval_request(leave), self.manager_user)
        self.assertEqual(leave.state, 'confirm')

    def test_hr_routes_answer_409_while_the_workflow_governs(self):
        leave = self.file_leave()
        self.login_as(self.officer)
        for action in ('approve', 'refuse'):
            response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': 'confirm'})
            self.assertEqual((response.status_code, response.json()['code']), (409, 'approval_governed'), response.text)
        dumped = self.api('GET', f'{LEAVES}/{leave.id}').json()
        self.assertEqual((dumped['can_approve'], dumped['can_refuse']), (False, False))
        with self.assertRaises(UserError):
            leave.with_user(self.officer).action_approve()

    def test_the_officer_cannot_skip_the_manager_stage(self):
        """Issue #237: a two-approval type needs the manager first, then HR."""
        leave = self.file_leave()
        record = self.approval_request(leave)
        self.assertFalse(record.with_user(self.officer)._operations_allowed_actions()['approve'])
        with self.assertRaises(AccessError):
            self.approve(record, self.officer)
        self.assertTrue(record.with_user(self.manager_user)._operations_allowed_actions()['approve'])
        self.approve(record, self.manager_user)
        self.assertTrue(record.with_user(self.officer)._operations_allowed_actions()['approve'])
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'confirm')
        self.approve(record, self.officer)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'validate')

    def test_without_a_published_process_the_hr_path_applies(self):
        self.env['liwan.hr.leave.settings'].create({'company_id': self.env.company.id, 'approval_mode': 'hr_only'})
        self.archive_process()
        leave = self.file_leave()
        self.assertFalse(leave.liwan_approval_request_ids)
        self.login_as(self.officer)
        self.assertEqual(self.api('POST', f'{LEAVES}/{leave.id}/approve', json={'expected_state': 'confirm'}).status_code, 200)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'validate')

    def test_without_a_published_process_the_manager_then_hr_decide_by_default(self):
        self.archive_process()
        leave = self.file_leave()
        self.assertFalse(leave.liwan_approval_request_ids)
        for user, status, state in (
            (self.officer, 403, 'confirm'), (self.manager_user, 200, 'validate1'), (self.officer, 200, 'validate'),
        ):
            self.login_as(user)
            response = self.api('POST', f'{LEAVES}/{leave.id}/approve', json={'expected_state': leave.state})
            self.assertEqual(response.status_code, status, response.text)
            leave.invalidate_recordset()
            self.assertEqual(leave.state, state)

    def test_hr_decides_open_and_new_requests_after_archiving_the_policy(self):
        pending = self.file_leave()
        new = self.file_leave(weeks=2)
        self.assertEqual(self.approval_request(new).state, 'pending')
        self.login_as(self.officer)
        self.assertEqual(self.api('POST', f'{LEAVES}/{pending.id}/approve', json={'expected_state': 'confirm'}).status_code, 409)
        record = self.approval_request(pending)
        self.login_as(self.officer)
        archived = self.api('DELETE', PROCESS, json={'revision': self.process.revision})
        self.assertEqual(archived.status_code, 200, archived.text)
        without_policy = self.file_leave(weeks=4)
        self.assertFalse(self.approval_request(without_policy))
        path = f'{LEAVES}/{pending.id}/approval'
        self.login_as(self.bystander)
        self.assertEqual(self.api('POST', path, json={'action': 'approve', 'revision': record.revision}).status_code, 404)
        self.login_as(self.manager_user)
        queue = self.api('GET', f'{LEAVES}?state=confirm')
        self.assertEqual(queue.status_code, 200, queue.text)
        self.assertIn(pending.id, [item['id'] for item in queue.json()['items']])
        summary = self.api('GET', path)
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertTrue(summary.json()['can_review'])
        result = self.api('POST', path, json={'action': 'approve', 'revision': record.revision})
        self.assertEqual(result.status_code, 200, result.text)
        self.login_as(self.officer)
        result = self.api('POST', path, json={'action': 'approve', 'revision': result.json()['revision']})
        self.assertEqual(result.status_code, 200, result.text)
        pending.invalidate_recordset()
        record.invalidate_recordset()
        self.assertEqual((pending.state, record.state, record.execution_count), ('validate', 'done', 1))

    def test_withdrawing_from_hr_withdraws_the_request(self):
        leave = self.file_leave()
        record = self.approval_request(leave)
        self.login_as(self.employee)
        response = self.api('POST', f'{LEAVES}/{leave.id}/cancel', json={})
        self.assertEqual(response.status_code, 200, response.text)
        record.invalidate_recordset()
        self.assertFalse(leave.exists())
        self.assertEqual(record.state, 'withdrawn')
        self.assertIn('withdrawn', record.event_ids.mapped('kind'))

    def _stage_states(self, record):
        return [(stage['skipped'], next(review.status for review in record.review_ids if review.sequence == stage['sequence'])) for stage in record.stage_snapshot]

    def _assert_manager_stage_skipped(self, leave):
        record = self.approval_request(leave)
        self.assertEqual((leave.state, record.state), ('confirm', 'pending'))
        self.assertEqual([stage['skipped'] for stage in record.stage_snapshot], [True, False])
        self.assertEqual(record.stage_snapshot[0]['reviewer_ids'], [])
        self.assertEqual(self._stage_states(record), [(True, 'approved'), (False, 'pending')])
        self.assertEqual(record.event_ids.filtered(lambda event: event.kind == 'stage_skipped').comment, 'Direct manager')
        self.assertNotIn(self.manager_user.id, record.stage_snapshot[1]['reviewer_ids'])
        return record

    def test_a_leave_without_a_manager_skips_the_manager_stage(self):
        self.staff.leave_manager_id = False
        leave = self.file_leave()
        record = self._assert_manager_stage_skipped(leave)
        self.assertFalse(record.with_user(self.manager_user)._operations_allowed_actions()['approve'])
        self.assertTrue(record.with_user(self.officer)._operations_allowed_actions()['approve'])
        self.assertFalse(record.description)
        self.login_as(self.employee)
        steps = self.api('GET', f'{LEAVES}/{leave.id}/approval').json()['steps']
        self.assertEqual([step['status'] for step in steps], ['skipped', 'pending'])
        self.approve(record, self.officer)
        leave.invalidate_recordset()
        record.invalidate_recordset()
        self.assertEqual((leave.state, record.state), ('validate', 'done'))

    def test_a_leave_whose_manager_is_the_employee_skips_the_manager_stage(self):
        self.staff.leave_manager_id = self.employee
        leave = self.file_leave()
        self._assert_manager_stage_skipped(leave)

    def _assert_one_hr_approval(self, weeks=0):
        record = self._assert_manager_stage_skipped(self.file_leave(weeks=weeks))
        self.assertEqual(self._approve_cold(record, self.officer), ('validate', 'done'))

    def test_a_manager_without_leave_read_is_skipped(self):
        self.service._liwan_replace_assignments(self.manager_user, [])
        self._assert_one_hr_approval()
        # The engine alone would accept a manager who reads approval requests but no leave.
        reader = self.env['liwan.access.role'].create({
            'name_ar': 'قارئ طلبات', 'type': 'custom', 'company_id': self.env.company.id,
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', '=', 'operations.requests.read')]).ids)],
        })
        self.service._liwan_replace_assignments(self.manager_user, [{'role_id': reader.id, 'company_id': self.env.company.id}])
        self.assertTrue(self.service._liwan_has_capability(self.manager_user, 'operations.requests.read'))
        self._assert_one_hr_approval(weeks=2)

    def test_an_inactive_manager_is_skipped(self):
        self.manager_user.active = False
        self._assert_one_hr_approval()

    def test_a_manager_of_another_company_is_skipped(self):
        company = self.env['res.company'].create({'name': 'LAO Away'})
        outsider = new_test_user(
            self.env, login='lao_away', password='lao_away_pass_123', name='Away', groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        self.service.with_company(company)._liwan_replace_assignments(outsider, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': company.id},
        ])
        self.staff.leave_manager_id = outsider
        self._assert_one_hr_approval()

    def test_a_manager_without_the_responsible_group_is_skipped(self):
        """Stock gives no group of its own to an approver who has it through HR, so it goes with the HR role."""
        self.staff.leave_manager_id = self.officer_two
        self.service._liwan_replace_assignments(self.officer_two, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
        ])
        self.assertFalse(self.officer_two.has_group('hr_holidays.group_hr_holidays_responsible'))
        self._assert_one_hr_approval()

    def test_an_officer_can_refuse_and_the_requester_can_withdraw_after_a_skipped_stage(self):
        self.staff.leave_manager_id = False
        refused = self.file_leave()
        record = self._assert_manager_stage_skipped(refused)
        self.reject(record, self.officer, 'No cover')
        refused.invalidate_recordset()
        self.assertEqual((refused.state, record.state), ('refuse', 'rejected'))
        withdrawn = self.file_leave(weeks=2)
        pending = self._assert_manager_stage_skipped(withdrawn)
        self.login_as(self.employee)
        self.assertEqual(self.api('POST', f'{LEAVES}/{withdrawn.id}/cancel', json={}).status_code, 200)
        pending.invalidate_recordset()
        self.assertEqual(pending.state, 'withdrawn')

    def _officer_employee(self, login, roles=('liwan_core.role_employee', 'liwan_hr.role_hr_manager')):
        """An employee who is also an HR leave officer, with no time-off approver and a leave balance."""
        user = self._user(login, 'Officer Employee', list(roles))
        employee = self.env['hr.employee'].create({'name': 'Officer Employee', 'user_id': user.id, 'company_id': self.env.company.id})
        self.env['hr.leave.allocation'].create({
            'employee_id': employee.id, 'holiday_status_id': self.annual.id, 'number_of_days': 30,
            'date_from': date.today().replace(month=1, day=1),
        }).action_approve()
        return user

    def test_an_officer_never_decides_their_own_leave(self):
        own = self._officer_employee('lao_self')
        leave = self.file_leave(own)
        record = self._assert_manager_stage_skipped(leave)
        self.assertEqual(sorted(record.stage_snapshot[1]['reviewer_ids']), sorted([self.officer.id, self.officer_two.id]))
        self.assertFalse(record.with_user(own)._operations_allowed_actions()['approve'])
        with self.assertRaises(AccessError):
            self.approve(record, own)
        with self.assertRaises(AccessError):
            self.reject(record, own)
        self.login_as(own)
        for action, payload in (('approve', {}), ('refuse', {'reason': 'x'})):
            response = self.api('POST', f'{LEAVES}/{leave.id}/{action}', json={'expected_state': 'confirm', **payload})
            self.assertEqual((response.status_code, response.json()['code']), (409, 'approval_governed'), response.text)
        for action in ('approve', 'reject'):
            response = self.api('POST', f'/api/v1/operations/requests/{record.id}/{action}', json={'revision': record.revision, 'comment': 'x'})
            self.assertEqual(response.status_code, 403, response.text)
        with self.assertRaises(UserError):
            leave.with_user(own).action_approve()
        with self.assertRaises(UserError):
            leave.with_user(own).action_refuse()
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'confirm')
        self.approve(record, self.officer)
        leave.invalidate_recordset()
        self.assertEqual(leave.state, 'validate')

    def test_a_leave_whose_only_officer_is_the_employee_is_refused_at_submission(self):
        own = self._officer_employee('lao_alone')
        group = self.env.ref('liwan_hr.group_cap_hr_leave_approve')
        for other in group.user_ids - own:
            self.service._liwan_replace_assignments(other, [{'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id}])
        self.assertEqual(group.user_ids, own)
        self.login_as(own)
        before = self.env['hr.leave'].search_count([])
        start = next_monday(0)
        response = self.api('POST', LEAVES, json={
            'leave_type_id': self.annual.id, 'date_from': start.isoformat(), 'date_to': start.isoformat(), 'notes': '',
        })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.env['hr.leave'].search_count([]), before)

    def test_hr_files_a_leave_on_behalf_and_the_employee_follows_it(self):
        leave = self.file_leave(self.officer, employee_id=self.staff.id)
        record = self.approval_request(leave)
        self.assertEqual(record.requester_id, self.officer)
        self.assertEqual(record.stage_snapshot[0]['reviewer_ids'], [self.manager_user.id])
        self.assertEqual(record.stage_snapshot[1]['reviewer_ids'], [self.officer_two.id])
        self.login_as(self.employee)
        self.assertEqual(self.api('GET', f'{LEAVES}/{leave.id}/approval').status_code, 200)

    def test_the_workflow_owns_the_leave_request_actions(self):
        leave = self.file_leave()
        record = self.approval_request(leave)
        actions = record.with_user(self.employee)._operations_allowed_actions()
        self.assertEqual((actions['withdraw'], actions['edit'], actions['return']), (False, False, False))
        with self.assertRaises(AccessError):
            record.with_user(self.employee).action_withdraw(record.revision)
        with self.assertRaises(AccessError):
            self.decide_return(record)
        with self.assertRaises(AccessError):
            record.with_user(self.employee).action_update(record.revision, 'Renamed', '')
        with self.assertRaises(AccessError):
            self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Direct', 'process_id': self.process.id, 'target_id': leave.id})

    def decide_return(self, record):
        record = record.with_user(self.manager_user)
        return record.action_return(record.revision, 'Please fix')

    def test_an_hr_manager_without_the_employee_role_can_file_a_leave(self):
        hr_only = self._user('lao_hronly', 'HR Only', ['liwan_hr.role_hr_manager'])
        leave = self.file_leave(hr_only, employee_id=self.staff.id)
        record = self.approval_request(leave)
        self.assertEqual((record.state, record.requester_id), ('pending', hr_only))
        self.assertEqual(record.stage_snapshot[0]['reviewer_ids'], [self.manager_user.id])

    def test_a_custom_role_with_leave_request_can_file_a_leave(self):
        permissions = self.env['liwan.access.permission'].search([('key', 'in', ['hr.leave.request', 'hr.leave.read', 'hr.employees.read'])])
        role = self.env['liwan.access.role'].create({
            'name_ar': 'مقدم إجازات', 'type': 'custom', 'company_id': self.env.company.id,
            'permission_ids': [(6, 0, permissions.ids)],
        })
        user = new_test_user(self.env, login='lao_custom', password='lao_custom_pass_123', name='Custom Requester', groups='liwan_core.group_employee')
        self.service._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': self.env.company.id}])
        employee = self.env['hr.employee'].create({'name': 'Custom Requester', 'user_id': user.id, 'company_id': self.env.company.id})
        self.env['hr.leave.allocation'].create({
            'employee_id': employee.id, 'holiday_status_id': self.annual.id, 'number_of_days': 30,
            'date_from': date.today().replace(month=1, day=1),
        }).action_approve()
        leave = self.file_leave(user)
        self.assertEqual(self.approval_request(leave).state, 'pending')
