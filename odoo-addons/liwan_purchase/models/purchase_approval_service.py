# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, models

from .access_service import ORDERS_APPROVE
from .purchase_approval_constants import APPROVAL_CONTEXT, APPROVAL_TOKEN
from odoo.addons.liwan_approval_service.models.common import (
    EXTERNAL_CLOSE,
    lock_or_conflict,
)
from odoo.addons.liwan_approval_service.models.operation_request import (
    OperationExecutionError,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

DECISION_COMMENT_MAX = 1000


def _refuse(code, message, status=422, field=None):
    raise LiwanAccessRule(code, message, field=field, status=status)


class LiwanPurchaseApprovalService(models.AbstractModel):
    """The approval of a purchase order: it is sent, taken back, approved or rejected.

    Every action locks the order first and then its request, on the revision the caller read, and runs as the caller:
    the engine decides who may. A final approval only stamps the order; its buyer confirms it. Callers pass values
    already parsed by ``serializers/approval.py``.
    """

    _name = 'liwan.purchase.approval.service'
    _description = 'LiwanOS Purchasing approval service'

    @api.model
    def _liwan_requests(self, order):
        return self.env['liwan.operation.request'].with_company(order.company_id).with_context(**{APPROVAL_CONTEXT: APPROVAL_TOKEN})

    @api.model
    def _liwan_bound_request(self, order):
        """The request the order is bound to, as the caller sees it, else 403: it is not theirs to act on."""
        request = order._liwan_approval_request().with_context(**{APPROVAL_CONTEXT: APPROVAL_TOKEN})
        if not request:
            _refuse('forbidden', 'this approval request is not available to you', status=403)
        return request

    @api.model
    def _liwan_submit(self, order_id, revision):
        """Send the draft order read at ``revision`` for approval under the company's purchase approval process.

        422 ``invalid_state`` unless it is a draft that needs approval, 422 ``approval_process_missing`` without a
        published process or a reviewer to decide a stage. The order is then frozen until it is decided or taken back.
        """
        order = self.env['liwan.purchase.order.service']._liwan_locked(order_id, revision)
        if order._liwan_wire_state() != 'draft':
            _refuse('invalid_state', f'a {order._liwan_wire_state()} order cannot be sent for approval')
        if not order._liwan_product_lines():
            _refuse('invalid', 'an order needs a product line to be sent for approval', field='lines')
        if not order._liwan_approval_required():
            _refuse('invalid_state', 'this order needs no approval')
        process = self.env['liwan.operation.process']._purchase_governing_process(order.company_id)
        if not process:
            _refuse('approval_process_missing', 'the company has no published purchase approval process', field='order_approval')
        with self.env.cr.savepoint():
            record = self._liwan_requests(order).create({
                'name': self.env._('Purchase order %(number)s', number=order.name)[:200], 'process_id': process.id, 'target_id': order.id,
            })
            record.action_submit(record.revision)
            order._liwan_protected_write({'liwan_approval_request_id': record.id})
            # The people the approval is about follow it: they never review it, but it is theirs to read and withdraw.
            subjects = order._liwan_approval_subjects() - record.participant_ids
            if subjects:
                record._ops_write({'participant_ids': [Command.link(user.id) for user in subjects]})
        return self._liwan_done(order, self.env._('Sent for approval.'))

    @api.model
    def _liwan_withdraw(self, order_id, revision):
        """Take the order back from approval, pending or approved, to a draft: its stamp is gone with the binding.

        Only whoever sent it, created it or buys it; 422 ``invalid_state`` for an order not in approval.
        """
        order = self.env['liwan.purchase.order.service']._liwan_locked(order_id, revision)
        wire = order._liwan_wire_state()
        if wire not in ('pending_approval', 'approved'):
            _refuse('invalid_state', f'a {wire} order is not in approval')
        if not order._liwan_may_release_approval(self.env.user):
            _refuse('forbidden', 'only the sender or the buyer of an order may withdraw its approval', status=403)
        request = self._liwan_bound_request(order)
        with self.env.cr.savepoint():
            lock_or_conflict(request, 'write')
            reason = self.env._('The order was taken back from approval.')
            if request.state == 'pending' and request.requester_id == self.env.user:
                request.action_withdraw(request.revision)
            elif request.state == 'pending':
                request.with_context(operations_external_close=EXTERNAL_CLOSE)._operations_close_externally(reason)
            else:
                request._ops_write({'revision': request.revision + 1})
                request._event('approval_released', reason)
            order._liwan_protected_write({'liwan_approval_request_id': False})
        return self._liwan_done(order, self.env._('Approval withdrawn.'))

    @api.model
    def _liwan_approve(self, order_id, revision):
        """Approve the order at the stage the caller reviews; the last stage stamps it for its buyer to confirm."""
        self.env['liwan.access.service']._liwan_require_decider()
        return self._liwan_decide(order_id, revision, 'approve', '')

    @api.model
    def _liwan_reject(self, order_id, revision, comment):
        """Reject the order with the required ``comment``: it is a draft again, and the reason is on it."""
        self.env['liwan.access.service']._liwan_require_decider()
        return self._liwan_decide(order_id, revision, 'reject', comment)

    @api.model
    def _liwan_decide(self, order_id, revision, action, comment):
        order = self.env['liwan.purchase.order.service']._liwan_locked(order_id, revision)
        if order._liwan_wire_state() != 'pending_approval':
            _refuse('invalid_state', 'the order is not waiting for approval')
        user = self.env.user
        request = self._liwan_bound_request(order)
        # The live right, now: a reviewer who lost the permission since the request was filed decides nothing.
        if not self.env['liwan.access.service']._liwan_has_capability(user, ORDERS_APPROVE, company=order.company_id):
            _refuse('forbidden', 'you may not approve purchase orders', status=403)
        if user in order._liwan_approval_subjects() or request.requester_id == user:
            _refuse('forbidden', 'the creator, the buyer and the sender of an order cannot decide it', status=403)
        lock_or_conflict(request, 'write')
        if request._purchase_approved_earlier():
            _refuse('forbidden', 'you approved an earlier stage of this order; another approver must decide the next one', status=403)
        if order._liwan_approval_digest() != request.purchase_digest:
            _refuse('approval_stale', 'the order changed after it was sent; withdraw the approval and send it again')
        try:
            if action == 'approve':
                request.action_approve(request.revision, '')
            else:
                request.action_reject(request.revision, comment)
        except OperationExecutionError:
            _refuse('approval_stale', 'the decision could not be recorded; withdraw the approval and send it again')
        message = self.env._('Rejected: %(comment)s', comment=comment) if action == 'reject' else self.env._('Approved.')
        return self._liwan_done(order, message)

    @api.model
    def _liwan_done(self, order, message):
        """Close one action: a new revision for the client to echo, the note in the chatter, a fresh read."""
        order._liwan_bump_revision()
        order.message_post(body=message)
        order.invalidate_recordset()
        return order
