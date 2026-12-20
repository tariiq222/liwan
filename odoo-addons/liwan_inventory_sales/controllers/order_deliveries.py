# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The delivery of a confirmed staff order.

The route needs Sales and Inventory both in the plan and both capabilities in the working company:
``sales.orders.confirm`` (the right to take an order forward) and ``inventory.stock.manage`` (the right to make a delivery).
Sales decides which order the caller reads and who may act on it; Inventory's stock engine makes the delivery transfers, in
the caller's own environment. The answer is the staff order, whose ``delivery`` block lists them. Nothing here uses ``sudo()``.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE
from odoo.addons.liwan_inventory_sales.serializers.order_delivery import (
    parse_delivery_body,
)
from odoo.addons.liwan_sales.models.access_service import ORDERS_CONFIRM
from odoo.addons.liwan_sales.serializers.order import dump_order


class SalesOrderDeliveriesController(http.Controller):

    @http.route('/api/v1/sales/orders/<int:order_id>/deliveries', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', 'inventory.enabled', operation='write')
    @requires_capability(ORDERS_CONFIRM, STOCK_MANAGE)
    def create_order_delivery(self, order_id, **payload):
        parse_delivery_body(payload)
        order = request.env['liwan.sales.service']._liwan_order(order_id)
        return dump_order(order._liwan_deliver(request.env.user), request.env.user)
