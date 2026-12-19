# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, LockError

from .access_service import ORDERS_MANAGE, RECEIPTS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import is_marked_write, marked

# The fields only the Purchasing services write: the revision a client reads and echoes, the approval request that
# stamps the order and the last decision on it. ``_liwan_protected_write`` marks the write; any other writer other than
# the superuser is refused.
PROTECTED_MARKER = 'liwan_purchase.order_protected_write'
PROTECTED_FIELDS = frozenset({'liwan_revision', 'liwan_approval_request_id', 'liwan_approval_decision'})
# The wire state of each stock state; the approval states (``pending_approval``, ``approved``) come from the approval
# request and are added by ``_liwan_wire_state``'s override.
STATE_WIRE = {'draft': 'draft', 'sent': 'draft', 'to approve': 'pending_approval', 'purchase': 'confirmed', 'cancel': 'cancelled'}
BILLING_WIRE = {'no': 'none', 'to invoice': 'to_bill', 'invoiced': 'billed'}
RECEIPT_WIRE = {'done': 'received', 'cancel': 'cancelled'}
# The wire states from which the order may still be cancelled without a receipt or a bill in the way.
CANCEL_FROM = ('draft', 'approved')


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # Read by a client and echoed on every write and action; every service write bumps it.
    liwan_revision = fields.Integer(default=1, required=True, copy=False, readonly=True)
    # The approval request that decides this order; set and cleared by the approval process only.
    liwan_approval_request_id = fields.Many2one(
        'liwan.operation.request', copy=False, readonly=True, ondelete='set null', index='btree_not_null',
    )

    _liwan_revision_positive = models.Constraint('CHECK(liwan_revision > 0)', 'the revision is a positive number')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(PROTECTED_FIELDS & set(vals) for vals in vals_list):
            raise AccessError(self.env._('The revision and the approval request of an order are set by the Purchasing services.'))
        return super().create(vals_list)

    def write(self, vals):
        if PROTECTED_FIELDS & set(vals) and not self.env.su and not is_marked_write(self, PROTECTED_MARKER, PROTECTED_FIELDS, vals):
            raise AccessError(self.env._('The revision and the approval request of an order are set by the Purchasing services.'))
        return super().write(vals)

    def _liwan_protected_write(self, vals):
        """Write ``vals`` (only ``PROTECTED_FIELDS``) on the orders, as the caller, marked as a service write."""
        with marked(self.env, {PROTECTED_MARKER: self.ids}):
            self.write(vals)

    # ---- locking and revision ----

    def _liwan_lock(self, revision):
        """The order locked and read again, once the caller's ``revision`` is the stored one.

        409 ``conflict`` when another transaction holds the row or the revision moved on: the caller read a stale
        order. A lock alone does not refresh a snapshot, so every action also writes the order's revision
        (``_liwan_bump_revision``): a transaction that began before another committed fails serialization on the next
        lock and Odoo runs it again on what that one left.
        """
        self.ensure_one()
        code = 'conflict'
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise LiwanAccessRule(code, 'this order is being changed right now; try again', status=409) from error
        self.invalidate_recordset()
        if self.liwan_revision != revision:
            raise LiwanAccessRule(code, 'the order changed since it was read', status=409)
        return self

    def _liwan_bump_revision(self):
        self.ensure_one()
        self._liwan_protected_write({'liwan_revision': self.liwan_revision + 1})

    # ---- derived state ----

    def _liwan_wire_state(self):
        """The state the wire shows: ``draft``, ``pending_approval``, ``approved``, ``confirmed`` or ``cancelled``.
        The approval process overrides this with ``super()`` to tell a draft from one pending or approved."""
        self.ensure_one()
        return STATE_WIRE[self.state]

    def _liwan_receipt_status(self):
        """``none`` (no receipt is expected: no goods line, or the order is not confirmed), ``pending``, ``partial`` or
        ``full`` of the goods lines, from stock's own receipt status."""
        self.ensure_one()
        return self.receipt_status or 'none'

    def _liwan_billing_status(self):
        self.ensure_one()
        return BILLING_WIRE[self.invoice_status]

    def _liwan_receipts(self):
        """The receipts (incoming transfers) of the goods lines, oldest first. Service lines have none."""
        self.ensure_one()
        return self.picking_ids.filtered(lambda picking: picking.picking_type_code == 'incoming').sorted('id')

    def _liwan_product_lines(self):
        self.ensure_one()
        return self.order_line.filtered(lambda line: not line.display_type and not line.is_downpayment)

    def _liwan_has_receipts(self):
        """Whether anything of the order was received: a received quantity on a line or a receipt that is done."""
        self.ensure_one()
        return any(line.product_uom_id.compare(line.qty_received, 0.0) > 0 for line in self._liwan_product_lines()) or any(
            picking.state == 'done' for picking in self._liwan_receipts()
        )

    def _liwan_has_bills(self):
        """Whether a vendor bill of the order is beyond draft (a posted bill; a cancelled one does not count)."""
        self.ensure_one()
        return any(bill.state not in ('cancel', 'draft') for bill in self.invoice_ids)

    def _liwan_receivable_lines(self):
        """The product lines with a quantity still to receive."""
        self.ensure_one()
        return self._liwan_product_lines().filtered(
            lambda line: line.product_uom_id.compare(line.product_qty, line.qty_received) > 0,
        )

    # ---- approval gate (the approval process builds on these) ----

    def _liwan_approval_required(self):
        """Whether the tenant's policy makes this order need approval before it is confirmed.

        ``off`` never, ``always`` for every order, ``above_threshold`` when the untaxed total, converted to the root
        company currency, is more than the threshold (equal is below). A foreign total with no rate on record needs
        approval: no rate means no amount to compare.
        """
        self.ensure_one()
        settings = self.env['liwan.purchase.settings']._liwan_current()
        if settings.order_approval == 'off':
            return False
        if settings.order_approval == 'always':
            return True
        root_currency = settings._liwan_currency()
        amount = self.amount_untaxed
        if self.currency_id != root_currency:
            root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
            if not self.env['res.currency.rate'].search_count([
                ('currency_id', '=', self.currency_id.id), ('company_id', 'in', (False, root.id)),
            ]):
                return True
            amount = self.currency_id._convert(
                amount, root_currency, root, fields.Date.context_today(self, self.date_order),
            )
        return root_currency.compare_amounts(amount, settings.order_threshold) > 0

    def _liwan_require_approval_stamp(self):
        """422 ``approval_required`` unless the order may be confirmed on the approval policy. The approval process
        replaces this with ``super()`` to accept the stamp of a final approval; here an order needs no approval, or it
        cannot be confirmed."""
        self.ensure_one()
        if self._liwan_approval_required():
            code = 'approval_required'
            raise LiwanAccessRule(code, 'this order needs approval before it is confirmed', status=422)

    def _liwan_approval_info(self):
        """``{required, state, request_id, last_decision}`` of the order's approval gate; the approval process
        overrides it with ``super()``. ``required`` only matters while the order can still be confirmed."""
        self.ensure_one()
        required = self._liwan_wire_state() == 'draft' and self._liwan_approval_required()
        return {'required': required, 'state': None, 'request_id': None, 'last_decision': None}

    def _liwan_approval_actions(self, keys):
        """The approval flags of ``actions`` for a caller holding ``keys``; none here, the approval process
        overrides it with ``super()``."""
        self.ensure_one()
        return {'submit_approval': False, 'withdraw_approval': False, 'approve': False, 'reject': False}

    def _liwan_confirmable(self, wire):
        """Whether an order in wire state ``wire`` may be confirmed now by its buyer: a draft that needs no approval.
        The approval process overrides it with ``super()`` to add the approved one."""
        self.ensure_one()
        return wire == 'draft' and not self._liwan_approval_required()

    def _liwan_state_domain(self, wire):
        """The search domain of an order in wire state ``wire``; the approval process overrides it with ``super()``
        for the two approval states, which no order has before it."""
        if wire == 'draft':
            return [('state', 'in', ('draft', 'sent'))]
        if wire in ('confirmed', 'cancelled'):
            return [('state', '=', 'purchase' if wire == 'confirmed' else 'cancel')]
        return [('id', 'in', [])]

    def _liwan_before_cancel(self):
        """Called before a cancel; the approval process overrides it with ``super()`` to release its request."""
        self.ensure_one()

    # ---- what the caller may do ----

    def _liwan_cancellable(self, wire):
        """Whether the order may be cancelled now: a draft or an approved order, or a confirmed one nothing of which
        was received or billed."""
        self.ensure_one()
        if wire in CANCEL_FROM:
            return True
        return wire == 'confirmed' and not self._liwan_has_receipts() and not self._liwan_has_bills()

    def _liwan_actions(self, user):
        """What ``user`` may do with this order now, as the wire carries it (the record page shows exactly these)."""
        self.ensure_one()
        keys = self.env['liwan.access.service']._liwan_capability_keys(user, company=self.company_id)
        manage = ORDERS_MANAGE in keys
        wire = self._liwan_wire_state()
        return {
            'edit': manage and wire == 'draft',
            **self._liwan_approval_actions(keys),
            'confirm': manage and self._liwan_confirmable(wire),
            'cancel': manage and self._liwan_cancellable(wire),
            'receive': RECEIPTS_MANAGE in keys and wire == 'confirmed' and bool(self._liwan_receivable_lines()),
        }
