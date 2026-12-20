# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models
from odoo.tools import float_compare

from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE, STOCK_READ
from odoo.addons.liwan_inventory_sales.serializers.order_delivery import (
    dump_delivery,
)
from odoo.addons.liwan_sales.models.access_service import ORDERS_CONFIRM
from odoo.addons.liwan_sales.models.sale_order import QUOTATION_STATES
from odoo.addons.liwan_sales.models.staff_billing import refuse

FEATURES = ('sales.enabled', 'inventory.enabled')
CONFIRMED = 'sale'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _liwan_delivers(self):
        """Whether the delivery mode in force for this order's company makes deliveries (the hook of ``liwan_inventory``)."""
        self.ensure_one()
        return self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled(self.company_id)

    def _liwan_goods_lines(self):
        return self.order_line.filtered(lambda line: not line.display_type and line.product_id.type == 'consu')

    def _liwan_lines_to_procure(self):
        """The goods lines whose delivery moves cover less than the quantity ordered: the lines stock procures again."""
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        return self._liwan_goods_lines().filtered(
            lambda line: float_compare(line._get_qty_procurement(), line.product_uom_qty, precision_digits=digits) < 0,
        )

    def _liwan_delivery_status(self, goods, to_procure):
        """``none`` (cancelled, or every delivery made was cancelled), ``delivered``, ``partial`` (some quantity delivered), ``to_create`` (a goods
        line without its delivery, while deliveries are on) or ``waiting`` (deliveries made, nothing delivered)."""
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        if self.state != CONFIRMED:
            return 'none'
        if all(float_compare(line.qty_delivered, line.product_uom_qty, precision_digits=digits) >= 0 for line in goods):
            return 'delivered'
        if any(float_compare(line.qty_delivered, 0.0, precision_digits=digits) > 0 for line in goods):
            return 'partial'
        if to_procure and self._liwan_delivers():
            return 'to_create'
        return 'waiting' if goods.move_ids.filtered(lambda move: move.state != 'cancel') else 'none'

    def _liwan_can_deliver(self, user, to_procure):
        """Whether ``user`` may make the delivery now: deliveries are on, the order is a confirmed unlocked staff document
        with a goods line to deliver, they act for it as in every Sales write, hold both capabilities in its company, and
        both applications can be written."""
        self.ensure_one()
        keys = self.env['liwan.access.service']._liwan_capability_keys(user, company=self.company_id)
        entitlement = self.env['liwan.entitlement.service']
        return bool(
            to_procure and self.liwan_staff_document and self.state == CONFIRMED and not self.locked and self._liwan_delivers()
            and self.env['liwan.sales.visibility']._liwan_acts_for(self, user)
            and all(key in keys for key in (ORDERS_CONFIRM, STOCK_MANAGE))
            and all(entitlement._liwan_feature_write(key) for key in FEATURES),
        )

    def _liwan_delivery(self, user):
        """The delivery block of the staff order shape for ``user``: None for a quotation, for an order without goods, and
        while no goods line has a delivery move unless the order is confirmed and deliveries are on. Quantities come from
        stock's own fields; the pickings, only for a caller who reads Inventory pickings in the order's company."""
        self.ensure_one()
        goods = self._liwan_goods_lines()
        if self.state in QUOTATION_STATES or not (goods.move_ids or (goods and self.state == CONFIRMED and self._liwan_delivers())):
            return None
        to_procure = self._liwan_lines_to_procure() if self.state == CONFIRMED else goods.browse()
        reads = self.env['liwan.access.service']._liwan_has_capability(user, STOCK_READ, company=self.company_id)
        pickings = self.picking_ids.filtered(lambda picking: picking.picking_type_code == 'outgoing').sorted('id') if reads else None
        return dump_delivery(self._liwan_delivery_status(goods, to_procure), goods, pickings, self._liwan_can_deliver(user, to_procure))

    def _liwan_deliver(self, user):
        """Make the delivery of this confirmed staff order, once: stock procures the goods lines that have no delivery yet.

        403 ``forbidden`` for an online order and for an order the caller does not act for; 409 ``conflict`` while another
        request holds the order; 422 ``order_not_confirmed``, ``delivery_off`` (deliveries are not on), ``order_locked``
        (stock procures nothing for a locked order) and ``nothing_to_deliver`` (every goods line already has its delivery,
        which a second call finds). The order is locked first, so two requests never both procure.
        """
        self.ensure_one()
        self.env['liwan.sales.visibility']._liwan_check_write(self, user)
        order = self.env['liwan.sales.billing']._liwan_lock(self)
        if order.state != CONFIRMED:
            refuse('order_not_confirmed', 'only a confirmed order is delivered')
        if not order._liwan_delivers():
            refuse('delivery_off', 'deliveries are off in the Sales settings')
        if order.locked:
            refuse('order_locked', 'unlock the order to deliver it')
        lines = order._liwan_lines_to_procure()
        if not lines:
            refuse('nothing_to_deliver', 'every goods line of this order already has its delivery')
        lines._action_launch_stock_rule()
        order.invalidate_recordset()
        return order

    def _liwan_staff_extras(self, user):
        return {**super()._liwan_staff_extras(user), 'delivery': self._liwan_delivery(user)}

    def _liwan_goods_left(self):
        """Whether a delivery of this order is done: its goods come back before it can be cancelled."""
        self.ensure_one()
        return any(picking.state == 'done' and picking.picking_type_code == 'outgoing' for picking in self.picking_ids)

    def _action_cancel(self):
        """403 ``transition_forbidden`` when the goods of one of these orders left, whoever asks: staff, the payments service
        for a cart or a booking, or a job. Stock would cancel the order and leave its done delivery behind."""
        if any(order._liwan_goods_left() for order in self):
            refuse('transition_forbidden', 'an order with a done delivery is not cancelled', status=403)
        return super()._action_cancel()

    def _liwan_actions(self, user):
        """The state table of Sales, with one rule added: an order with a delivery done to the customer is not cancelled
        (the goods come back first; customer returns are not in this version)."""
        actions = super()._liwan_actions(user)
        actions['cancel'] = actions['cancel'] and not self._liwan_goods_left()
        return actions
