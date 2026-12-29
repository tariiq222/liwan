# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The subscription terms of a quotation and what they change in the rules of Sales. A cycle means "this quotation opens a
subscription": Subscriptions then bills every product line of it every cycle, and Sales invoices none of it."""
from odoo import api, fields, models

from odoo.addons.liwan_subscriptions.models.periods import CYCLES

ADMIN_FIELDS = ('liwan_subscription_admin_name', 'liwan_subscription_admin_login')
# The workspace administrator and address, kept on the order only until the subscription holds them or the order is cancelled.
WORKSPACE_FIELDS = (*ADMIN_FIELDS, 'liwan_subscription_workspace_slug')
TERMS_FIELDS = ('liwan_subscription_cycle', 'liwan_founding_ends_on', *WORKSPACE_FIELDS)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    liwan_subscription_cycle = fields.Selection([(cycle, cycle) for cycle in CYCLES], copy=False, readonly=True)
    # The first billing day the seller agreed: the founding period is the free days before it.
    liwan_founding_ends_on = fields.Date(copy=False, readonly=True)
    liwan_subscription_admin_name = fields.Char(copy=False, readonly=True)
    liwan_subscription_admin_login = fields.Char(copy=False, readonly=True)
    liwan_subscription_workspace_slug = fields.Char(copy=False, readonly=True)
    # The subscription this order opened and is the contract of.
    liwan_subscription_id = fields.Many2one('liwan.subscription', copy=False, readonly=True, ondelete='restrict')
    # Whether the subscription ended free and unbilled. Computed elevated: a salesperson may not read Subscriptions.
    liwan_subscription_released = fields.Boolean(compute='_compute_liwan_subscription_released', compute_sudo=True)

    _liwan_subscription_unique = models.UniqueIndex(
        '(liwan_subscription_id) WHERE liwan_subscription_id IS NOT NULL', 'a subscription has one contract',
    )

    @api.depends(
        'liwan_subscription_id.ended_on', 'liwan_subscription_id.founding_ends_on',
        'liwan_subscription_id.charge_ids.settlement', 'liwan_subscription_id.charge_ids.invoice_id',
    )
    def _compute_liwan_subscription_released(self):
        for order in self:
            subscription = order.liwan_subscription_id
            order.liwan_subscription_released = bool(
                subscription.ended_on and subscription.ended_on < subscription.founding_ends_on
                and not subscription.charge_ids.filtered(lambda charge: charge.settlement or charge.invoice_id),
            )

    def _liwan_actions(self, user):
        """An order that opened a subscription is never reopened (a returning customer gets a new quotation), and is
        cancelled only once that subscription ended free and unbilled."""
        actions = super()._liwan_actions(user)
        if self.liwan_subscription_id:
            actions['reopen'] = False
            actions['cancel'] = actions['cancel'] and self.liwan_subscription_released
        return actions

    def _action_cancel(self):
        """A cancelled or declined quotation keeps neither the administrator it named nor the address."""
        result = super()._action_cancel()
        self.filtered(lambda order: any(order[name] for name in WORKSPACE_FIELDS)).write(dict.fromkeys(WORKSPACE_FIELDS, False))
        return result

    @api.depends(
        'liwan_subscription_id.ended_refund_due', 'liwan_subscription_id.refund_due_at',
        'transaction_ids.payment_id.move_id.line_ids.amount_residual',
        'transaction_ids.payment_id.move_id.line_ids.parent_state',
    )
    def _compute_liwan_refund_due_amount(self):
        """Recognize the open money due back after end/cancellation, or held founding failure. This amount permits recording
        an already-executed refund; source permission independently holds any new payout until execution is proved stopped."""
        super()._compute_liwan_refund_due_amount()
        for order in self.filtered('liwan_subscription_id'):
            subscription = order.liwan_subscription_id
            execution = subscription._liwan_founding_execution_record()
            held_due = subscription.refund_due and execution and execution.state != 'confirmed'
            due = order.state == 'cancel' or subscription.ended_refund_due or held_due
            order.liwan_refund_due_amount = order._liwan_refund_open_amount(order._liwan_own_payments(('done',)).payment_id) if due else 0.0

    def _liwan_refund_recordable_amount(self):
        amount = super()._liwan_refund_recordable_amount()
        subscription = self.liwan_subscription_id
        execution = subscription and subscription._liwan_founding_execution_record()
        if execution and execution.state != 'confirmed':
            amount = max(amount, self._liwan_refund_open_amount(self._liwan_own_payments(('done',)).payment_id))
        return amount

    def _liwan_attention(self, summary):
        """Also a paid quotation whose subscription could not be opened: only staff can confirm it now."""
        waits = self.liwan_subscription_cycle and self.state == 'sent' and self.liwan_answer_mode and not self.is_expired and not self._has_to_be_signed()
        return super()._liwan_attention(summary) or ('payment_awaits_confirmation' if waits and self._liwan_reached() else None)

    @api.depends('liwan_subscription_cycle')
    def _compute_liwan_billed_elsewhere(self):
        """Subscriptions bills an order with terms."""
        super()._compute_liwan_billed_elsewhere()
        self.filtered('liwan_subscription_cycle').liwan_billed_elsewhere = True
