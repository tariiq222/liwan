# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .access_service import ORDERS_APPROVE, ORDERS_MANAGE, READ
from .purchase_approval_constants import (
    APPROVAL_CONTEXT,
    APPROVAL_TOKEN,
    APPROVERS,
    KIND,
)


class PurchaseOperationsRequest(models.Model):
    """The approval request of one purchase order.

    The purchasing approval service files, withdraws and decides it (the token in the context); the engine's decision
    hooks reach the order only through ``_execute_approved`` and ``_execute_rejected``, and only while the order is the
    one the request was filed for. A final approval only stamps the order: the buyer confirms it.
    """

    _inherit = 'liwan.operation.request'

    # The order this request decides; the indexed relation the freeze, the stamp and the visibility use.
    purchase_order_id = fields.Many2one('purchase.order', ondelete='set null', index='btree_not_null', check_company=True, copy=False, readonly=True)
    # What the order held when it was sent: a later change to it voids the decision.
    purchase_digest = fields.Char(readonly=True, copy=False)

    _purchase_target_kind = models.Constraint(
        "CHECK((purchase_order_id IS NULL AND purchase_digest IS NULL) OR execution_kind = 'purchase_order')",
        'only a purchase order approval has an order as its target',
    )

    @api.model
    def _purchase_order(self, order_id):
        if isinstance(order_id, bool) or not isinstance(order_id, int) or order_id <= 0:
            raise ValidationError(self.env._('Choose a valid purchase order.'))
        order = self.env['purchase.order'].search([('id', '=', order_id), ('company_id', '=', self.env.company.id)], limit=1)
        if not order:
            raise AccessError(self.env._('The purchase order is not available.'))
        return order

    def _purchase_bound_order(self):
        """The order this request decides, still waiting on it and unchanged since it was sent."""
        self.ensure_one()
        order = self.purchase_order_id
        if not order or order.liwan_approval_request_id != self or order.state not in ('draft', 'sent'):
            raise ValidationError(self.env._('The purchase order is no longer waiting on this request.'))
        if order._liwan_approval_digest() != self.purchase_digest:
            raise ValidationError(self.env._('The purchase order changed after it was sent. Withdraw it and send it again.'))
        return order

    def _purchase_decision(self, decision, comment):
        user = self.env.user
        return {
            'decision': decision, 'comment': comment or None,
            'decided_by': {'id': user.id, 'user_id': user.id, 'name': user.name},
            'decided_at': fields.Datetime.now().isoformat(timespec='seconds') + 'Z',
        }

    def _purchase_approved_earlier(self):
        """Whether the caller already approved a stage of this cycle: the stages of one order need different people.

        The engine would let one holder of the approver permission decide every stage of the default process, so a second
        stage would check nothing. The stage reviews are rebuilt at every submission, so only this cycle's count.
        """
        self.ensure_one()
        return any(review.status == 'approved' and review.done_by == self.env.user for review in self.review_ids)

    def _decidable_reviews(self):
        reviews = super()._decidable_reviews()
        if self.execution_kind == KIND and reviews:
            # One stage per decision even when the stored snapshot was taken under the single mode: the stages of one
            # order need different people, so one call never validates and executes more than the current stage.
            reviews = reviews[:1]
        return reviews

    def _purchase_can_decide(self):
        """Whether the caller is a current reviewer of this request who has not approved an earlier stage of it."""
        self.ensure_one()
        return (
            self.state == 'pending' and self.requester_id != self.env.user
            and bool(self._decidable_reviews()) and not self._purchase_approved_earlier()
        )

    @api.model
    def _operations_target_values(self, process, target_id):
        if process.execution_kind != KIND:
            return super()._operations_target_values(process, target_id)
        if self.env.context.get(APPROVAL_CONTEXT) is not APPROVAL_TOKEN:
            raise AccessError(self.env._('Purchase orders are sent for approval from the order.'))
        order = self._purchase_order(target_id)
        return {'purchase_order_id': order.id, 'purchase_digest': order._liwan_approval_digest()}

    @api.model
    def _operations_creation_capability(self, execution_kind):
        # Whoever buys files, withdraws and submits the request of an order; the Operations create permission is not needed.
        return ORDERS_MANAGE if execution_kind == KIND else super()._operations_creation_capability(execution_kind)

    def _operations_prepare_submission(self, process):
        if process.execution_kind != KIND:
            return super()._operations_prepare_submission(process)
        order = self._purchase_order(self.purchase_order_id.id)
        if (order.liwan_approval_request_id or order._liwan_wire_state() != 'draft' or not order._liwan_approval_required()
                or process != self.env['liwan.operation.process']._purchase_governing_process(order.company_id)
                or order._liwan_approval_digest() != self.purchase_digest):
            raise AccessError(self.env._('The purchase order is no longer available for approval.'))
        return super()._operations_prepare_submission(process)

    def _operations_subject_users(self):
        if self.execution_kind != KIND:
            return super()._operations_subject_users()
        order = self._purchase_order(self.purchase_order_id.id)
        return order.create_uid | order.user_id

    def _operations_resolve_reviewers(self, key):
        if self.process_id.execution_kind != KIND or key != APPROVERS:
            return super()._operations_resolve_reviewers(key)
        return self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, ORDERS_APPROVE)

    def _operations_eligible_reviewers(self, users, capability):
        users = super()._operations_eligible_reviewers(users, capability)
        if self.execution_kind != KIND:
            return users
        # A reviewer reads the order and its company's orders as themselves, or has nothing to decide on.
        order = self._purchase_order(self.purchase_order_id.id)
        service = self.env['liwan.access.service']
        return users.filtered(lambda user: service._liwan_has_capability(user, READ, company=self.company_id) and order.with_user(user).with_context(
            allowed_company_ids=[self.company_id.id], liwan_capability_scope=None,
        ).has_access('read'))

    def _execute_approved(self):
        if self.execution_kind != KIND:
            return super()._execute_approved()
        # The only effect of the final approval is the stamp: the request is done and bound, and the buyer confirms.
        self._purchase_bound_order()._liwan_protected_write({'liwan_approval_decision': self._purchase_decision('approved', self._purchase_approval_comment('approved'))})
        return True

    def _execute_rejected(self):
        if self.execution_kind != KIND:
            return super()._execute_rejected()
        order = self.purchase_order_id
        if not order or order.liwan_approval_request_id != self:
            raise ValidationError(self.env._('The purchase order is no longer waiting on this request.'))
        comment = self._purchase_approval_comment('rejected')
        # The order leaves the approval: it is a draft again, and the stamp of this request is gone with the binding.
        order._liwan_protected_write({
            'liwan_approval_request_id': False, 'liwan_approval_decision': self._purchase_decision('rejected', comment),
        })
        return True

    def _purchase_approval_comment(self, kind):
        return self.event_ids.filtered(lambda event: event.kind == kind and event.cycle == self.cycle)[-1:].comment

    def _operations_target(self):
        if not self.purchase_order_id:
            return super()._operations_target()
        order = self.env['purchase.order'].search([('id', '=', self.purchase_order_id.id)], limit=1)
        return {'id': order.id, 'name': order.name, 'href': f'/purchase/{order.id}'} if order else None

    def _operations_allowed_actions(self):
        actions = super()._operations_allowed_actions()
        if self.execution_kind == KIND:
            # Every action is the order's: its record page files, withdraws and decides.
            actions.update({key: False for key in actions})
        return actions

    def _purchase_require_token(self, message):
        if self.execution_kind == KIND and self.env.context.get(APPROVAL_CONTEXT) is not APPROVAL_TOKEN:
            raise AccessError(message)

    def action_update(self, revision, name, description):
        if self.execution_kind == KIND:
            raise AccessError(self.env._('A purchase order approval request cannot be edited.'))
        return super().action_update(revision, name, description)

    def action_return(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        if self.execution_kind == KIND:
            raise AccessError(self.env._('A purchase order approval request cannot be returned for editing.'))
        return super().action_return(revision, comment)

    def action_submit(self, revision):
        self._purchase_require_token(self.env._('Send a purchase order for approval from the order.'))
        return super().action_submit(revision)

    def action_approve(self, revision, comment=''):
        self.env['liwan.access.service']._liwan_require_decider()
        self._purchase_require_token(self.env._('Decide a purchase order approval from the order.'))
        return super().action_approve(revision, comment)

    def action_reject(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        self._purchase_require_token(self.env._('Decide a purchase order approval from the order.'))
        return super().action_reject(revision, comment)

    def action_withdraw(self, revision, comment=''):
        self._purchase_require_token(self.env._('Withdraw a purchase order approval from the order.'))
        return super().action_withdraw(revision, comment)
