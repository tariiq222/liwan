# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_approval_service.models.operation_request import (
    OperationExecutionError,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_pmo.tests.common import LiwanPmoCase


@tagged('post_install', '-at_install', 'liwan')
class TestOperationsCompletion(LiwanPmoCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_probe_feature(cls, key='pmo.enabled', enabled=True)
        cls.service = cls.env['liwan.access.service']
        reviewer_role = cls.env.ref('liwan_operations.role_operations_reviewer')
        manager_role = cls.env.ref('liwan_operations.role_operations_manager')
        pmo_role = cls.env.ref('liwan_pmo.role_pmo_manager')
        cls.service._liwan_replace_assignments(cls.manager, [{'role_id': pmo_role.id, 'company_id': cls.env.company.id}, {'role_id': reviewer_role.id, 'company_id': cls.env.company.id}, {'role_id': manager_role.id, 'company_id': cls.env.company.id}])
        cls.service._liwan_replace_assignments(cls.employee, [{'role_id': cls.env.ref('liwan_core.role_employee').id, 'company_id': cls.env.company.id}])
        cls.project = cls.env['project.project'].create({'name': 'Bridge project', 'user_id': cls.manager.id, 'liwan_completion_approval': 'project_manager', 'company_id': cls.env.company.id})
        cls.process = cls.env['liwan.operation.process'].with_user(cls.manager).create({'name': 'Complete a task'})
        cls.process.with_user(cls.manager).action_configure(0, 'Complete a task', '', 'pmo_completion', [{'name': 'PMO approval', 'reviewer_ids': [], 'resolver': 'pmo_completion_reviewer'}])
        cls.process.with_user(cls.manager).action_publish(1)

    def _operation(self):
        task = self.env['project.task'].create({'name': 'Complete with operations', 'project_id': self.project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        record = self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Completion request', 'process_id': self.process.id, 'target_id': task.id})
        record.action_submit(0)
        return record, task

    def test_non_pmo_target_ref_delegates_without_looking_up_a_task(self):
        record = self.env['liwan.operation.request'].new({
            'name': 'Other application request',
            'execution_kind': 'approval',
            'target_ref': {'claim_id': 73},
        })
        self.assertIsNone(record._operations_target())

    def test_withdrawing_an_unsubmitted_draft_keeps_native_pending_completion(self):
        task = self.env['project.task'].create({
            'name': 'Native pending completion', 'project_id': self.project.id,
            'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)],
        })
        task.with_user(self.employee)._liwan_request_completion()
        revision = task.liwan_completion_revision
        record = self.env['liwan.operation.request'].with_user(self.employee).create({
            'name': 'Unsubmitted completion', 'process_id': self.process.id, 'target_id': task.id,
        })
        record.action_withdraw(record.revision)
        task.invalidate_recordset()
        self.assertEqual(record.state, 'withdrawn')
        self.assertEqual((task.liwan_completion_pending, task.liwan_completion_revision), (True, revision))

    def test_withdrawing_a_stale_operation_keeps_the_newer_completion(self):
        record, task = self._operation()
        task.with_user(self.manager)._liwan_return_completion(task.liwan_completion_revision, 'Revise')
        task.with_user(self.employee)._liwan_request_completion()
        revision = task.liwan_completion_revision
        record.action_withdraw(record.revision)
        task.invalidate_recordset()
        self.assertEqual(record.state, 'withdrawn')
        self.assertEqual((task.liwan_completion_pending, task.liwan_completion_revision), (True, revision))

    def test_withdrawing_current_operation_releases_its_completion(self):
        record, task = self._operation()
        record.action_withdraw(record.revision)
        task.invalidate_recordset()
        self.assertEqual(record.state, 'withdrawn')
        self.assertFalse(task.liwan_completion_pending)

    def test_invalid_completion_revision_rolls_back_operation_withdrawal(self):
        record, task = self._operation()
        record._ops_write({'target_ref': {'id': task.id, 'revision': 'invalid'}})
        event_ids = record.event_ids.ids
        with self.assertRaises(UserError):
            record.action_withdraw(record.revision)
        record.invalidate_recordset()
        task.invalidate_recordset()
        self.assertEqual(record.state, 'pending')
        self.assertEqual(record.event_ids.ids, event_ids)
        self.assertTrue(task.liwan_completion_pending)

    def test_completion_uses_original_pmo_policy_once(self):
        record, task = self._operation()
        self.assertTrue(task.liwan_completion_pending)
        self.assertNotEqual(task.state, '1_done')
        record.with_user(self.manager).action_approve(1)
        self.assertEqual((record.state, record.execution_count, task.state), ('done', 1, '1_done'))
        self.assertFalse(task.liwan_completion_pending)

    def test_task_approval_uses_the_shared_engine(self):
        record, task = self._operation()
        record.with_user(self.manager).action_approve(record.revision)
        self.assertEqual((record.state, record.execution_count, task.state), ('done', 1, '1_done'))

    def test_the_operations_path_adds_no_second_pmo_completion_row(self):
        record, task = self._operation()
        record.with_user(self.manager).action_approve(1)
        pmo_rows = self.env['mail.message'].sudo().search([
            ('liwan_task_id', '=', task.id),
            ('liwan_notification_kind', 'in', ('completion_requested', 'completion_accepted')),
        ])
        self.assertFalse(pmo_rows, 'the operations bell already tells the reviewer and the requester')

    def test_an_independent_pmo_decision_makes_operation_stale(self):
        record, task = self._operation()
        task.with_user(self.manager)._liwan_accept_completion(task.liwan_completion_revision)
        with self.assertRaises(OperationExecutionError):
            record.with_user(self.manager).action_approve(1)
        record.invalidate_recordset()
        self.assertEqual((record.state, record.execution_count), ('pending', 0))
        self.assertEqual(task.state, '1_done')

    def test_other_company_or_hidden_target_is_not_allowed(self):
        other_project = self.env['project.project'].create({'name': 'Private project', 'user_id': self.manager.id, 'company_id': self.env.company.id, 'liwan_completion_approval': 'project_manager'})
        task = self.env['project.task'].create({'name': 'Private task', 'project_id': other_project.id, 'company_id': self.env.company.id})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Foreign target', 'process_id': self.process.id, 'target_id': task.id})

    def test_older_assigned_target_is_not_hidden_by_newer_ineligible_tasks(self):
        older = self.env['project.task'].create({'name': 'Older eligible task', 'project_id': self.project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        self.env['project.task'].create([{'name': f'Newer other task {i}', 'project_id': self.project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.manager.id)]} for i in range(51)])
        targets = self.process.with_user(self.employee)._operations_targets('')
        self.assertIn(older.id, [target['id'] for target in targets])

    def test_each_project_manager_reviews_its_own_completion(self):
        other_manager = new_test_user(self.env, login='pmo_other_manager', password='pmo_other_manager_123', groups='liwan_core.group_employee')
        service = self.env['liwan.access.service']
        service._liwan_replace_assignments(other_manager, [
            {'role_id': self.env.ref('liwan_pmo.role_pmo_manager').id, 'company_id': self.env.company.id},
            {'role_id': self.env.ref('liwan_operations.role_operations_reviewer').id, 'company_id': self.env.company.id},
        ])
        other_project = self.env['project.project'].create({'name': 'Second project', 'user_id': other_manager.id, 'liwan_completion_approval': 'project_manager', 'company_id': self.env.company.id})
        task = self.env['project.task'].create({'name': 'Second project task', 'project_id': other_project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        record = self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Completion request', 'process_id': self.process.id, 'target_id': task.id})
        record.action_submit(0)
        self.assertEqual(record.stage_snapshot[-1]['reviewer_ids'], [other_manager.id])
        record.with_user(other_manager).action_approve(1)
        self.assertEqual((record.state, task.state), ('done', '1_done'))

    def test_the_final_stage_needs_the_review_capability_not_read(self):
        # A project manager designated by the task's own project is its reviewer, but reviewing the
        # operations request stays a separate grant: reading operations never decides one.
        read_only_manager = new_test_user(
            self.env, login='pmo_read_only_manager', password='pmo_read_only_123',
            groups='liwan_core.group_employee,project.group_project_manager')
        self.service._liwan_replace_assignments(read_only_manager, [
            {'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.env.company.id},
            {'role_id': self.env.ref('liwan_operations.role_operations_manager').id, 'company_id': self.env.company.id},
        ])
        project = self.env['project.project'].create({'name': 'Read-only manager project', 'user_id': read_only_manager.id, 'liwan_completion_approval': 'project_manager', 'company_id': self.env.company.id})
        task = self.env['project.task'].create({'name': 'Read-only manager task', 'project_id': project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        record = self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Completion request', 'process_id': self.process.id, 'target_id': task.id})
        self.assertTrue(self.service._liwan_has_capability(read_only_manager, 'operations.requests.read', record=record))
        self.assertFalse(self.service._liwan_has_capability(read_only_manager, 'operations.requests.review', record=record))
        # The stage is refused rather than handed to someone who may only read operations.
        with self.assertRaises(LiwanAccessRule) as error, self.env.cr.savepoint():
            record.action_submit(0)
        self.assertEqual((error.exception.code, error.exception.status), ('pmo_completion_reviewer_unavailable', 422))
        record.invalidate_recordset()
        self.assertEqual((record.state, task.state), ('draft', '01_in_progress'))
        self.assertFalse(task.liwan_completion_pending)

    def test_rejection_releases_the_task_to_its_previous_state(self):
        record, task = self._operation()
        previous_state, previous_revision = task.state, task.liwan_completion_revision
        record.with_user(self.manager).action_reject(1, 'Not finished yet')
        task.invalidate_recordset()
        self.assertEqual(record.state, 'rejected')
        self.assertEqual(task.state, previous_state)
        self.assertFalse(task.liwan_completion_pending)
        self.assertGreater(task.liwan_completion_revision, previous_revision)

    def _two_stage_operation(self, stage_reviewer):
        process = self.env['liwan.operation.process'].with_user(self.manager).create({'name': 'Two stage completion'})
        process.with_user(self.manager).action_configure(0, 'Two stage completion', '', 'pmo_completion', [
            {'name': 'Early review', 'reviewer_ids': [stage_reviewer.id]},
            {'name': 'PMO approval', 'reviewer_ids': [], 'resolver': 'pmo_completion_reviewer'},
        ])
        process.with_user(self.manager).action_publish(1)
        task = self.env['project.task'].create({'name': 'Two stage task', 'project_id': self.project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        record = self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Completion request', 'process_id': process.id, 'target_id': task.id})
        record.action_submit(0)
        return record, task

    def _early_reviewer(self, login, role_keys):
        user = new_test_user(self.env, login=login, password=f'{login}_123', groups='liwan_core.group_employee')
        self.service._liwan_replace_assignments(user, [{'role_id': self.env.ref(key).id, 'company_id': self.env.company.id} for key in role_keys])
        return user

    def test_an_early_stage_reviewer_can_reject_without_being_the_designated_reviewer(self):
        early = self._early_reviewer('pmo_early_reviewer', ['liwan_core.role_employee', 'liwan_operations.role_operations_reviewer'])
        record, task = self._two_stage_operation(early)
        self.assertFalse(self.service._liwan_has_capability(early, 'pmo.tasks.approve', record=task))
        previous_revision = task.liwan_completion_revision
        record.with_user(early).action_reject(record.revision, 'Not ready')
        task.invalidate_recordset()
        self.assertEqual(record.state, 'rejected')
        self.assertFalse(task.liwan_completion_pending)
        self.assertEqual(task.state, '01_in_progress')
        self.assertGreater(task.liwan_completion_revision, previous_revision)

    def test_the_designated_reviewer_alone_accepts_the_final_stage(self):
        early = self._early_reviewer('pmo_early_accept', ['liwan_core.role_employee', 'liwan_operations.role_operations_reviewer'])
        record, task = self._two_stage_operation(early)
        with self.assertRaises(AccessError):
            task.with_user(early)._liwan_accept_completion(task.liwan_completion_revision)
        record.with_user(early).action_approve(record.revision)
        record.with_user(self.manager).action_approve(record.revision)
        self.assertEqual((record.state, task.state), ('done', '1_done'))

    def test_an_early_rejection_does_not_widen_access(self):
        blind = self._early_reviewer('pmo_blind_reviewer', ['liwan_operations.role_operations_reviewer'])
        record, task = self._two_stage_operation(blind)
        with self.assertRaises(OperationExecutionError):
            record.with_user(blind).action_reject(record.revision, 'No task read')
        record.invalidate_recordset()
        task.invalidate_recordset()
        self.assertEqual(record.state, 'pending')
        self.assertTrue(task.liwan_completion_pending)
        outsider = self._early_reviewer('pmo_outsider', ['liwan_core.role_employee', 'liwan_operations.role_operations_reviewer'])
        with self.assertRaises(AccessError):
            record.with_user(outsider).action_reject(record.revision, 'Not a stage reviewer')
        with self.assertRaises(AccessError):
            record.with_user(self.employee).action_reject(record.revision, 'Requester')

    def _reject_late(self, record):
        record.with_user(self.manager).action_reject(record.revision, 'Late rejection')
        record.invalidate_recordset()
        self.assertEqual(record.state, 'rejected')

    def test_a_late_rejection_after_native_acceptance_closes_only_the_operation(self):
        record, task = self._operation()
        task.with_user(self.manager)._liwan_accept_completion(task.liwan_completion_revision)
        revision = task.liwan_completion_revision
        self._reject_late(record)
        task.invalidate_recordset()
        self.assertEqual((task.state, task.liwan_completion_revision), ('1_done', revision))

    def test_a_late_rejection_after_a_native_return_leaves_the_return_note_and_revision(self):
        record, task = self._operation()
        task.with_user(self.manager)._liwan_return_completion(task.liwan_completion_revision, 'Back to you')
        revision = task.liwan_completion_revision
        self._reject_late(record)
        task.invalidate_recordset()
        self.assertEqual((task.liwan_completion_pending, task.liwan_completion_return_note, task.liwan_completion_revision), (False, 'Back to you', revision))

    def test_a_late_rejection_never_releases_a_newer_task_request(self):
        record, task = self._operation()
        task.with_user(self.manager)._liwan_return_completion(task.liwan_completion_revision, 'Back to you')
        task.with_user(self.employee)._liwan_request_completion()
        revision = task.liwan_completion_revision
        with self.assertRaises(OperationExecutionError), self.env.cr.savepoint():
            record.with_user(self.manager).action_approve(record.revision)
        record.invalidate_recordset()
        self.assertEqual((record.state, record.execution_count), ('pending', 0))
        self._reject_late(record)
        task.invalidate_recordset()
        self.assertEqual((task.liwan_completion_pending, task.liwan_completion_revision, task.liwan_completion_requested_by), (True, revision, self.employee))

    def test_publishing_needs_the_designated_reviewer_as_the_final_stage(self):
        process = self.env['liwan.operation.process'].with_user(self.manager).create({'name': 'Named final stage'})
        process.with_user(self.manager).action_configure(0, 'Named final stage', '', 'pmo_completion', [{'name': 'PMO approval', 'reviewer_ids': [self.manager.id]}])
        with self.assertRaises(LiwanAccessRule) as error, self.env.cr.savepoint():
            process.with_user(self.manager).action_publish(1)
        self.assertEqual((error.exception.code, error.exception.status, error.exception.field), ('pmo_completion_final_reviewer_required', 422, 'steps'))
        process.invalidate_recordset()
        self.assertEqual(process.state, 'draft')
        process.with_user(self.manager).action_configure(1, 'Named final stage', '', 'pmo_completion', [
            {'name': 'Early review', 'reviewer_ids': [self.manager.id]},
            {'name': 'PMO approval', 'reviewer_ids': [], 'resolver': 'pmo_completion_reviewer'},
        ])
        process.with_user(self.manager).action_publish(2)
        task = self.env['project.task'].create({'name': 'Corrected process task', 'project_id': self.project.id, 'company_id': self.env.company.id, 'user_ids': [(4, self.employee.id)]})
        record = self.env['liwan.operation.request'].with_user(self.employee).create({'name': 'Completion request', 'process_id': process.id, 'target_id': task.id})
        record.action_submit(0)
        self.assertEqual((record.state, task.liwan_completion_pending), ('pending', True))
