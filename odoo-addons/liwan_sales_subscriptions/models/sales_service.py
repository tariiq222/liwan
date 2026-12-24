# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import LockError

from .sale_order import TERMS_FIELDS
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_sales.models.sales_service import QUIET
from odoo.addons.liwan_subscriptions.models.subscription import (
    NAME_MAX,
    clean_login,
    clean_text,
)


class LiwanSalesService(models.AbstractModel):
    _inherit = 'liwan.sales.service'

    @api.model
    def _liwan_set_subscription_terms(self, order_id, values):
        """Write the subscription terms ``values`` (``cycle``, ``founding_ends_on``, ``admin_name``, ``admin_login``, parsed)
        on the caller's draft ``order_id``, once they could open: 422 otherwise, and nothing is saved."""
        order = self._liwan_writable(order_id, 'edit')
        if values['founding_ends_on'] < self.env['liwan.subscription']._liwan_today(order.company_id):
            code = 'invalid'
            raise LiwanAccessRule(code, 'the first billing day is not before today', field='founding_ends_on', status=422)
        order.with_context(**QUIET).write({
            'liwan_subscription_cycle': values['cycle'], 'liwan_founding_ends_on': values['founding_ends_on'],
            'liwan_subscription_admin_name': clean_text(values['admin_name'], 'admin_name', NAME_MAX, required=True),
            'liwan_subscription_admin_login': clean_login(values['admin_login']),
        })
        order._liwan_check_subscription(order.user_id, needs_lines=False)
        return order

    @api.model
    def _liwan_clear_subscription_terms(self, order_id):
        """Make the caller's draft ``order_id`` an ordinary quotation again."""
        order = self._liwan_writable(order_id, 'edit')
        order.with_context(**QUIET).write(dict.fromkeys(TERMS_FIELDS, False))
        return order

    @api.model
    def _liwan_send(self, order_id):
        """A quotation that could not open its subscription is not sent: the refusal undoes the send, its mail included."""
        order = super()._liwan_send(order_id)
        order._liwan_require_openable()
        return order

    @api.model
    def _liwan_share_link(self, order_id):
        path = super()._liwan_share_link(order_id)
        self._liwan_order(order_id)._liwan_require_openable()
        return path

    @api.model
    def _liwan_move(self, order, action):
        """Confirming an order with subscription terms opens its subscription in the same transaction, whoever confirms. The
        order row is locked first, so two confirmations open one."""
        if action != 'confirm' or not order.liwan_subscription_cycle:
            return super()._liwan_move(order, action)
        try:
            order.lock_for_update(allow_referencing=True)
        except LockError as error:
            code = 'conflict'
            raise LiwanAccessRule(code, 'this order is being confirmed right now; try again', status=409) from error
        order.invalidate_recordset()
        super()._liwan_move(order, action)
        order._liwan_open_subscription()
        return order
