# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .leave_approval_constants import (
    APPROVER,
    KIND,
    LEAVE_APPROVAL_CONTEXT,
    LEAVE_APPROVAL_TOKEN,
    LEAVE_REQUEST,
    OFFICERS,
    REJECTING_CONTEXT,
)
from .notification_types import FINAL_APPROVAL_KIND, FIRST_APPROVAL_KIND


class HrOperationsRequest(models.Model):
    _inherit = 'liwan.operation.request'

    # The leave this request decides; the indexed relation the governed check and the visibility rules use.
    hr_leave_id = fields.Many2one('hr.leave', ondelete='set null', index='btree_not_null', readonly=True)

    @api.model
    def _operations_leave(self, leave_id):
        if isinstance(leave_id, bool) or not isinstance(leave_id, int) or leave_id <= 0:
            raise ValidationError(self.env._('Choose a valid leave request.'))
        leave = self.env['hr.leave'].search([('id', '=', leave_id), ('company_id', '=', self.env.company.id)], limit=1)
        if not leave:
            raise AccessError(self.env._('The leave request is not available.'))
        return leave

    @api.model
    def _operations_target_values(self, process, target_id):
        if process.execution_kind != KIND:
            return super()._operations_target_values(process, target_id)
        if self.env.context.get(LEAVE_APPROVAL_CONTEXT) is not LEAVE_APPROVAL_TOKEN:
            raise AccessError(self.env._('Leave requests are submitted from the leave form.'))
        leave = self._operations_leave(target_id)
        return {'hr_leave_id': leave.id, 'target_ref': {'write_date': fields.Datetime.to_string(leave.write_date)}}

    @api.model
    def _operations_creation_capability(self, execution_kind):
        # Whoever may request leave files its approval request; the operations create permission is not needed.
        return LEAVE_REQUEST if execution_kind == KIND else super()._operations_creation_capability(execution_kind)

    def _operations_prepare_submission(self, process):
        if process.execution_kind != KIND:
            return super()._operations_prepare_submission(process)
        self.env['liwan.entitlement.service']._liwan_require_leave()
        leave = self._operations_leave(self.hr_leave_id.id)
        if leave.state != 'confirm':
            raise ValidationError(self.env._('Only a pending leave request can be submitted for approval.'))
        return super()._operations_prepare_submission(process)

    def _operations_subject_users(self):
        if self.execution_kind != KIND:
            return super()._operations_subject_users()
        return self._operations_leave(self.hr_leave_id.id).employee_id.user_id

    def _operations_resolve_reviewers(self, key):
        if self.process_id.execution_kind != KIND or key not in (APPROVER, OFFICERS):
            return super()._operations_resolve_reviewers(key)
        if key == APPROVER:
            return self._operations_leave(self.hr_leave_id.id)._liwan_direct_manager()
        return self.env.ref('liwan_hr.group_cap_hr_leave_approve').user_ids

    def _operations_notify_participants(self):
        # The leave tells its approvers and its employee itself.
        return self.execution_kind != KIND and super()._operations_notify_participants()

    def _hr_leave_notify_reviewers(self):
        """Tell the reviewers of the stage now open; an approval that settles the leave is asked for as the final one.

        The last stage asks only those who can settle it. The caller may no longer read the leave: a manager replaced
        after it was filed still decides the stage that names them.
        """
        self.ensure_one()
        leave = self.env['hr.leave'].browse(self.hr_leave_id.id)
        stages = self._operations_open_stages()
        if not leave or not stages:
            return
        reviewers = self._hr_leave_live_reviewers(stages[0])
        last = len(stages) == 1
        settling = reviewers.filtered(
            lambda user: (last or self.stage_approval_mode == 'single')
            and all(user.id in stage['reviewer_ids'] for stage in stages)
            and leave._liwan_completes_approval(user, self.company_id),
        )
        leave._liwan_notify_approvers(FINAL_APPROVAL_KIND, stages[0]['sequence'], settling, self.company_id)
        if not last:
            leave._liwan_notify_approvers(FIRST_APPROVAL_KIND, stages[0]['sequence'], reviewers - settling, self.company_id)

    def _hr_leave_live_reviewers(self, stage):
        """The reviewers a snapshot ``stage`` names who may still decide it: active members who hold its capability.

        Membership comes first: the caller may not read the account of somebody who left the company.
        """
        service = self.env['liwan.access.service']
        members = self.env['res.users'].browse(stage['reviewer_ids']).filtered(
            lambda user: self.company_id.id in service._liwan_membership_company_ids(user),
        )
        return self._operations_eligible_reviewers(members.filtered('active'), stage['capability'])

    def _hr_leave_require_settling_reviewer(self):
        """Refuse a leave whose last stage names nobody who can settle it: it could only ever be rejected."""
        reviewers = self.env['res.users'].browse(self.stage_snapshot[-1]['reviewer_ids'])
        if not any(self.env['hr.leave']._liwan_completes_approval(user, self.company_id) for user in reviewers):
            raise self.process_id._operations_missing_reviewer(self.review_ids.sorted('sequence')[-1:].definition_id)

    def _decidable_reviews(self):
        """Leave the last stage to somebody who can settle the leave, when one approval would cover it with earlier ones."""
        reviews = super()._decidable_reviews()
        if self.execution_kind != KIND or len(reviews) < 2:
            return reviews
        last = self.review_ids.sorted('sequence')[-1:]
        if last not in reviews or self.env['hr.leave']._liwan_completes_approval(self.env.user, self.company_id):
            return reviews
        return reviews - last

    def _hr_leave_for_decision(self, *, rejecting=False):
        """The leave, still waiting and unchanged since it was requested, in the decider's identity."""
        self.env['liwan.entitlement.service']._liwan_require_leave()
        target = self.target_ref or {}
        env_self = self.with_context(**{REJECTING_CONTEXT: (LEAVE_APPROVAL_TOKEN, self.id)}) if rejecting else self
        leave = env_self._operations_leave(self.hr_leave_id.id)
        if leave.state != 'confirm' or fields.Datetime.to_string(leave.write_date) != target.get('write_date'):
            raise ValidationError(self.env._('The leave request changed after it was submitted. Withdraw it and submit a new one.'))
        if leave.employee_id.user_id == self.env.user:
            raise AccessError(self.env._('A leave request cannot be decided by its own employee.'))
        return leave.with_context(**{LEAVE_APPROVAL_CONTEXT: LEAVE_APPROVAL_TOKEN})

    def _execute_approved(self):
        if self.execution_kind != KIND:
            return super()._execute_approved()
        leave = self._hr_leave_for_decision()
        if not leave._liwan_completes_approval(self.env.user, self.company_id):
            raise AccessError(self.env._('You cannot approve this leave request at its current stage.'))
        leave.action_approve()
        leave._liwan_notify_decision()
        return True

    def _execute_rejected(self):
        if self.execution_kind != KIND:
            return super()._execute_rejected()
        leave = self._hr_leave_for_decision(rejecting=True)
        leave.action_refuse()
        comment = self.event_ids.filtered(lambda event: event.kind == 'rejected')[-1:].comment
        if comment:
            leave.message_post(body=comment)
        leave._liwan_notify_decision()
        return True

    def _operations_target(self):
        if not self.hr_leave_id:
            return super()._operations_target()
        leave = self.env['hr.leave'].search([('id', '=', self.hr_leave_id.id)], limit=1)
        return {'id': leave.id, 'name': self.name, 'href': f'/hr/leave/{leave.id}'} if leave else None

    def _operations_allowed_actions(self):
        actions = super()._operations_allowed_actions()
        if self.execution_kind == KIND:
            actions.update({'edit': False, 'submit': False, 'return': False, 'withdraw': False})
        return actions

    def action_update(self, revision, name, description):
        if self.execution_kind == KIND:
            raise AccessError(self.env._('A leave request cannot be edited.'))
        return super().action_update(revision, name, description)

    def action_submit(self, revision):
        if self.execution_kind != KIND:
            return super().action_submit(revision)
        with self.env.cr.savepoint():
            super().action_submit(revision)
            self._hr_leave_require_settling_reviewer()
        self._hr_leave_notify_reviewers()
        return self

    def action_approve(self, revision, comment=''):
        result = super().action_approve(revision, comment)
        if self.execution_kind == KIND and self.state == 'pending':
            self._hr_leave_notify_reviewers()
        return result

    def action_return(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        if self.execution_kind == KIND:
            raise AccessError(self.env._('A leave request cannot be returned for editing.'))
        return super().action_return(revision, comment)

    def action_withdraw(self, revision, comment=''):
        if self.execution_kind == KIND and self.env.context.get(LEAVE_APPROVAL_CONTEXT) is not LEAVE_APPROVAL_TOKEN:
            raise AccessError(self.env._('Withdraw a leave request from the leave form.'))
        return super().action_withdraw(revision, comment)
