# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# The final stage of a completion process never names users: it names the reviewer the task's own
# project designates, so one process serves every project and every project manager.
COMPLETION_REVIEWER = 'pmo_completion_reviewer'


class OperationsPmoProcess(models.Model):
    _inherit = 'liwan.operation.process'

    @api.model
    def _operations_feature(self, execution_kind):
        if execution_kind == 'pmo_completion':
            return 'pmo.enabled'
        return super()._operations_feature(execution_kind)

    @api.model
    def _operations_reviewer_resolvers(self, execution_kind):
        resolvers = super()._operations_reviewer_resolvers(execution_kind)
        if execution_kind != 'pmo_completion':
            return resolvers
        return (*resolvers, {'key': COMPLETION_REVIEWER, 'label': self.env._('The designated completion reviewer of the task'), 'capability': 'operations.requests.review'})

    def _operations_require_designated_final_stage(self):
        final = self.step_ids.sorted('sequence')[-1:]
        if final.reviewer_resolver != COMPLETION_REVIEWER:
            code = 'pmo_completion_final_reviewer_required'
            raise LiwanAccessRule(
                code,
                self.env._('The final stage must use the designated PMO completion reviewer. Choose that reviewer as the final stage and publish again.'),
                field='steps',
            )

    def _operations_check_publishable(self):
        super()._operations_check_publishable()
        if self.execution_kind == 'pmo_completion':
            self._operations_require_designated_final_stage()

    def _operations_missing_reviewer(self, definition):
        if self.execution_kind != 'pmo_completion' or definition.operations_reviewer_resolver != COMPLETION_REVIEWER:
            return super()._operations_missing_reviewer(definition)
        return LiwanAccessRule(
            'pmo_completion_reviewer_unavailable',
            self.env._('The designated completion reviewer of this task is unavailable. Ask a project administrator to confirm the designated reviewer and that they hold the operations review capability.'),
        )

    @api.model
    def _operations_execution_kinds(self):
        kinds = super()._operations_execution_kinds()
        if self.env['liwan.entitlement.service']._liwan_feature_write('pmo.enabled'):
            return (*kinds, {'key': 'pmo_completion', 'label': self.env._('Complete a project task')})
        return kinds

    def _operations_targets(self, q):
        if self.execution_kind != 'pmo_completion':
            return super()._operations_targets(q)
        self.env['liwan.entitlement.service'].require_read('pmo.enabled')
        self.env['liwan.access.service']._liwan_require_capability('pmo.tasks.read')
        tasks = self.env['project.task'].search([('company_id', '=', self.env.company.id), ('active', '=', True), ('project_id.liwan_completion_approval', '!=', 'none'), ('name', 'ilike', q), ('state', 'not in', ['1_done', '1_canceled']), '|', '&', ('user_ids', 'in', [self.env.uid]), ('liwan_completion_pending', '=', False), '&', ('liwan_completion_pending', '=', True), ('liwan_completion_requested_by', '=', self.env.uid)], limit=50, order='id desc')
        return [{'id': task.id, 'name': task.name, 'href': f'/projects/{task.project_id.id}/tasks/{task.id}'} for task in tasks if task._liwan_can_request_completion() or (task.liwan_completion_pending and task.liwan_completion_requested_by == self.env.user)]


class OperationsPmoRequest(models.Model):
    _inherit = 'liwan.operation.request'

    @api.model
    def _operations_task(self, task_id):
        self.env['liwan.entitlement.service'].require_read('pmo.enabled')
        if isinstance(task_id, bool) or not isinstance(task_id, int) or task_id <= 0:
            raise ValidationError(self.env._('Choose a valid task.'))
        task = self.env['project.task'].search([('id', '=', task_id), ('company_id', '=', self.env.company.id)], limit=1)
        if not task or not self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'pmo.tasks.read', record=task):
            raise AccessError(self.env._('The task is not available.'))
        return task

    @api.model
    def _operations_target_values(self, process, target_id):
        if process.execution_kind != 'pmo_completion':
            return super()._operations_target_values(process, target_id)
        task = self._operations_task(target_id)
        if not task._liwan_can_request_completion() and not (task.liwan_completion_pending and task.liwan_completion_requested_by == self.env.user):
            raise AccessError(self.env._('You cannot request completion for this task.'))
        return {'target_ref': {'id': task.id, 'revision': 0}}

    def _operations_resolve_reviewers(self, key):
        if self.execution_kind != 'pmo_completion' or key != COMPLETION_REVIEWER:
            return super()._operations_resolve_reviewers(key)
        task = self._operations_task((self.target_ref or {}).get('id'))
        reviewer = task._liwan_completion_reviewer()
        return reviewer if reviewer and task._liwan_reviewer_eligible(reviewer) else self.env['res.users']

    def _operations_prepare_submission(self, process):
        if process.execution_kind != 'pmo_completion':
            return super()._operations_prepare_submission(process)
        self.env['liwan.entitlement.service'].require('pmo.enabled')
        task = self._operations_task((self.target_ref or {}).get('id'))
        process._operations_require_designated_final_stage()
        if not task.liwan_completion_pending:
            task.with_context(liwan_skip_completion_notice=True)._liwan_request_completion()
        elif task.liwan_completion_requested_by != self.env.user:
            raise AccessError(self.env._('Only the original completion requester can submit this operation.'))
        self._ops_write({'target_ref': {'id': task.id, 'revision': task.liwan_completion_revision}})
        return True

    def _execute_approved(self):
        if self.execution_kind != 'pmo_completion':
            return super()._execute_approved()
        self.env['liwan.entitlement.service'].require('pmo.enabled')
        target = self.target_ref or {}
        task = self._operations_task(target.get('id'))
        # The native method locks and rechecks revision, current designated
        # reviewer and original PMO capability, in this caller's real identity.
        task.with_context(liwan_skip_completion_notice=True)._liwan_accept_completion(target.get('revision'))
        return True

    def _execute_rejected(self):
        if self.execution_kind != 'pmo_completion':
            return super()._execute_rejected()
        self.env['liwan.entitlement.service'].require('pmo.enabled')
        target = self.target_ref or {}
        task = self._operations_task(target.get('id'))
        # The approval engine already proved the caller is the current stage reviewer (any stage, with
        # the review capability), so the designated PMO reviewer is not needed to release the task. A
        # rejection must also close its own operation after the task moved on (a native PMO decision,
        # a closed task or a newer request), so the task is released only while this exact request is
        # still the pending one and is never written otherwise.
        revision = target.get('revision')
        task._liwan_refresh_completion(revision)
        if task._liwan_completion_request_is_current(revision):
            task._liwan_clear_completion_request(invalidate=True)
        return True

    def _operations_target(self):
        if self.execution_kind != 'pmo_completion' or not self.target_ref:
            return super()._operations_target()
        try:
            task = self._operations_task(self.target_ref.get('id'))
        except AccessError:
            return None
        return {'id': task.id, 'name': task.name, 'href': f'/projects/{task.project_id.id}/tasks/{task.id}'}

    def action_withdraw(self, revision, comment=''):
        with self.env.cr.savepoint():
            result = super().action_withdraw(revision, comment)
            if self.execution_kind == 'pmo_completion' and self.target_ref:
                task = self._operations_task(self.target_ref.get('id'))
                task_revision = self.target_ref.get('revision')
                task._liwan_refresh_completion(task_revision)
                if task._liwan_completion_request_is_current(task_revision):
                    task._liwan_withdraw_completion(task_revision)
            return result
