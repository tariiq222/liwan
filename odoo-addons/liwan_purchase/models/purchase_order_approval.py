# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import json

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .access_service import ORDERS_APPROVE, ORDERS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# What an order in approval cannot change: who it is for, in what currency, and what it buys.
FROZEN_ORDER_FIELDS = frozenset({'partner_id', 'currency_id', 'company_id', 'order_line'})
FROZEN_LINE_FIELDS = frozenset({'order_id', 'product_id', 'product_qty', 'product_uom_id', 'price_unit', 'discount', 'tax_ids', 'display_type'})
# Read from the request by the ORM itself (stored related fields): nobody writes them.
DERIVED_FIELDS = frozenset({'liwan_approval_state', 'liwan_approved_digest'})
DIGEST_PRECISION = '.6f'


def _frozen():
    code = 'approval_frozen'
    return LiwanAccessRule(code, 'the order is in approval and cannot be changed', status=422)


class PurchaseOrderApproval(models.Model):
    """The approval gate of a purchase order: what the request decided, the freeze while it decides, and the stamp.

    The approval request lives apart from the order and is visible only to its own participants. The order carries the
    two facts every reader of the order needs (the request's state and what it was sent with), as stored fields the ORM
    keeps up to date from the request, and the last decision as a service-written record.
    """

    _inherit = 'purchase.order'

    # The state of the bound request (pending while it waits, done once finally approved), null when unbound.
    liwan_approval_state = fields.Selection(related='liwan_approval_request_id.state', store=True, readonly=True, copy=False)
    # What the bound request was sent with; the stamp holds only while the order still hashes to it.
    liwan_approved_digest = fields.Char(related='liwan_approval_request_id.purchase_digest', store=True, readonly=True, copy=False)
    # ``{decision, comment, decided_by, decided_at}`` of the last final decision on this order.
    liwan_approval_decision = fields.Json(copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(DERIVED_FIELDS & set(vals) for vals in vals_list):
            raise AccessError(self.env._('The approval state of an order comes from its approval request.'))
        return super().create(vals_list)

    def write(self, vals):
        keys = set(vals)
        if DERIVED_FIELDS & keys and not self.env.su:
            raise AccessError(self.env._('The approval state of an order comes from its approval request.'))
        if FROZEN_ORDER_FIELDS & keys and any(order._liwan_frozen() for order in self):
            raise _frozen()
        return super().write(vals)

    def unlink(self):
        if any(order._liwan_frozen() for order in self):
            raise _frozen()
        return super().unlink()

    def _liwan_frozen(self):
        """Whether the order waits on an approval or holds one it has not used: a draft with a bound live request."""
        self.ensure_one()
        return self.state in ('draft', 'sent') and self.liwan_approval_state in ('pending', 'done')

    def _liwan_approval_digest(self):
        """A hash of what the approver decides on: the company, the vendor, the currency and each line's product,
        quantity and price. Changing any of them after the request was sent voids the decision."""
        self.ensure_one()
        lines = sorted(
            (line.product_id.id, format(line.product_qty, DIGEST_PRECISION), format(line.price_unit, DIGEST_PRECISION))
            for line in self._liwan_product_lines()
        )
        payload = json.dumps([self.company_id.id, self.partner_id.id, self.currency_id.id, lines], separators=(',', ':'))
        return hashlib.sha256(payload.encode()).hexdigest()

    def _liwan_approval_subjects(self):
        """The users the approval is about: who created the order and who buys it. They never review it."""
        self.ensure_one()
        return self.create_uid | self.user_id

    # ---- the gate, from the approval request ----

    def _liwan_wire_state(self):
        wire = super()._liwan_wire_state()
        if wire != 'draft':
            return wire
        return {'pending': 'pending_approval', 'done': 'approved'}.get(self.liwan_approval_state, wire)

    def _liwan_state_domain(self, wire):
        if wire == 'draft':
            return [('state', 'in', ('draft', 'sent')), ('liwan_approval_state', 'not in', ('pending', 'done'))]
        if wire in ('pending_approval', 'approved'):
            return [('state', 'in', ('draft', 'sent')), ('liwan_approval_state', '=', 'pending' if wire == 'pending_approval' else 'done')]
        return super()._liwan_state_domain(wire)

    def _liwan_approval_info(self):
        info = super()._liwan_approval_info()
        return {
            **info, 'state': self.liwan_approval_state or None,
            'request_id': self.liwan_approval_request_id.id or None, 'last_decision': self.liwan_approval_decision or None,
        }

    def _liwan_approval_request(self):
        """The bound approval request the caller may see (its requester, a reviewer or the buyer), else an empty recordset."""
        self.ensure_one()
        return self.env['liwan.operation.request'].search([('id', '=', self.liwan_approval_request_id.id)], limit=1)

    def _liwan_may_release_approval(self, user):
        """Whether ``user`` may take the order back from approval: whoever sent it, created it or buys it."""
        self.ensure_one()
        if user in self._liwan_approval_subjects():
            return True
        request = self._liwan_approval_request()
        return bool(request) and request.requester_id == user

    def _liwan_approval_actions(self, keys):
        self.ensure_one()
        user = self.env.user
        wire = self._liwan_wire_state()
        manage = ORDERS_MANAGE in keys
        request = self._liwan_approval_request() if wire == 'pending_approval' and ORDERS_APPROVE in keys else None
        decides = bool(request) and user not in self._liwan_approval_subjects() and request._purchase_can_decide()
        return {
            'submit_approval': manage and wire == 'draft' and self._liwan_approval_required(),
            'withdraw_approval': manage and wire in ('pending_approval', 'approved') and self._liwan_may_release_approval(user),
            'approve': decides,
            'reject': decides,
        }

    def _liwan_confirmable(self, wire):
        return wire == 'approved' or super()._liwan_confirmable(wire)

    def _liwan_require_approval_stamp(self):
        """An order sent for approval waits for its decision; an approved one is confirmed on its stamp (the request
        done and bound, the order unchanged since); any other needs no stamp or cannot be confirmed."""
        self.ensure_one()
        wire = self._liwan_wire_state()
        if wire == 'pending_approval':
            code = 'approval_required'
            raise LiwanAccessRule(code, 'this order is waiting for its approval', status=422)
        if wire == 'approved':
            if self.liwan_approved_digest != self._liwan_approval_digest():
                code = 'approval_stale'
                raise LiwanAccessRule(code, 'the order changed after it was approved; withdraw the approval and send it again', status=422)
            return
        super()._liwan_require_approval_stamp()

    def _liwan_before_cancel(self):
        """A cancelled order gives up its approval: the stamp cannot be used again. The request keeps its history."""
        super()._liwan_before_cancel()
        if self.liwan_approval_request_id:
            self._liwan_protected_write({'liwan_approval_request_id': False})


class PurchaseOrderLineApproval(models.Model):
    _inherit = 'purchase.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        orders = self.env['purchase.order'].browse([vals['order_id'] for vals in vals_list if vals.get('order_id')])
        if any(order._liwan_frozen() for order in orders):
            raise _frozen()
        return super().create(vals_list)

    def write(self, vals):
        if FROZEN_LINE_FIELDS & set(vals) and any(order._liwan_frozen() for order in self.order_id):
            raise _frozen()
        return super().write(vals)

    def unlink(self):
        if any(order._liwan_frozen() for order in self.order_id):
            raise _frozen()
        return super().unlink()
