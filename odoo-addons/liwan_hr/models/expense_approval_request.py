# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, ValidationError

from .expense_approval_process import APPROVERS, MANAGER
from .expense_constants import KIND, WRITE_CONTEXT, WRITE_TOKEN

CLAIM = 'liwan.hr.expense.claim'
SUBMIT = 'hr.expenses.submit'


class HrExpenseOperationsRequest(models.Model):
    """The approval request of one expense claim in ``process`` mode.

    The claim files and withdraws it under the write token; the reviewers' decisions reach the claim only through
    ``_execute_approved`` and ``_execute_rejected``, and only while the claim is the one the request was filed for.
    """

    _inherit = 'liwan.operation.request'

    @api.model
    def _operations_claim(self, claim_id):
        if isinstance(claim_id, bool) or not isinstance(claim_id, int) or claim_id <= 0:
            raise ValidationError(self.env._('Choose a valid expense claim.'))
        claim = self.env[CLAIM].search([('id', '=', claim_id), ('company_id', '=', self.env.company.id)], limit=1)
        if not claim:
            raise AccessError(self.env._('The expense claim is not available.'))
        return claim

    @api.model
    def _operations_target_values(self, process, target_id):
        if process.execution_kind != KIND:
            return super()._operations_target_values(process, target_id)
        if self.env.context.get(WRITE_CONTEXT) is not WRITE_TOKEN:
            raise AccessError(self.env._('Expense claims are submitted from the claim form.'))
        claim = self._operations_claim(target_id)
        # The revision the claim holds as it goes to review: a later change to it voids the decision.
        return {'target_ref': {'claim_id': claim.id, 'revision': claim.revision}}

    @api.model
    def _operations_creation_capability(self, execution_kind):
        return SUBMIT if execution_kind == KIND else super()._operations_creation_capability(execution_kind)

    def _operations_prepare_submission(self, process):
        if process.execution_kind != KIND:
            return super()._operations_prepare_submission(process)
        if self._operations_claim(self.target_ref['claim_id']).state != 'submitted':
            raise ValidationError(self.env._('Only a submitted expense claim can go to its approval process.'))
        return super()._operations_prepare_submission(process)

    def _operations_subject_users(self):
        if self.execution_kind != KIND:
            return super()._operations_subject_users()
        return self._operations_claim(self.target_ref['claim_id']).employee_user_id

    def _operations_resolve_reviewers(self, key):
        if self.process_id.execution_kind != KIND or key not in (MANAGER, APPROVERS):
            return super()._operations_resolve_reviewers(key)
        claim = self._operations_claim(self.target_ref['claim_id'])
        if key == MANAGER:
            return claim.employee_id.parent_id.user_id
        return self.env.ref('liwan_hr.group_cap_hr_expenses_approve').user_ids

    def _hr_expense_for_decision(self):
        """The claim, still waiting on this request and unchanged since it was filed, ready to take the decision."""
        target = self.target_ref or {}
        claim = self._operations_claim(target.get('claim_id'))
        if (claim.state != 'submitted' or claim.approval_mode != 'process' or claim.liwan_approval_request_id != self
                or claim.revision != target.get('revision')):
            raise ValidationError(self.env._('The expense claim changed after it was submitted. Withdraw it and submit a new one.'))
        if claim.employee_user_id == self.env.user:
            raise AccessError(self.env._('An expense claim cannot be decided by its own employee.'))
        return claim.with_context(**{WRITE_CONTEXT: WRITE_TOKEN})

    def _execute_approved(self):
        if self.execution_kind != KIND:
            return super()._execute_approved()
        self._hr_expense_for_decision()._liwan_decide(True)
        return True

    def _execute_rejected(self):
        if self.execution_kind != KIND:
            return super()._execute_rejected()
        reason = self.event_ids.filtered(lambda event: event.kind == 'rejected')[-1:].comment
        self._hr_expense_for_decision()._liwan_decide(False, reason)
        return True

    def _operations_target(self):
        claim_id = (self.target_ref or {}).get('claim_id') if self.execution_kind == KIND else None
        if not claim_id:
            return super()._operations_target()
        claim = self.env[CLAIM].search([('id', '=', claim_id)], limit=1)
        return {'id': claim.id, 'name': claim.name, 'href': f'/hr/expenses/{claim.id}'} if claim else None

    def _operations_allowed_actions(self):
        actions = super()._operations_allowed_actions()
        if self.execution_kind == KIND:
            actions.update({'edit': False, 'submit': False, 'return': False, 'withdraw': False})
        return actions

    def action_update(self, revision, name, description):
        if self.execution_kind == KIND:
            raise AccessError(self.env._('An expense claim request cannot be edited.'))
        return super().action_update(revision, name, description)

    def action_return(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        if self.execution_kind == KIND:
            raise AccessError(self.env._('An expense claim cannot be returned for editing.'))
        return super().action_return(revision, comment)

    def action_withdraw(self, revision, comment=''):
        if self.execution_kind == KIND and self.env.context.get(WRITE_CONTEXT) is not WRITE_TOKEN:
            raise AccessError(self.env._('Withdraw an expense claim from the claim form.'))
        return super().action_withdraw(revision, comment)
