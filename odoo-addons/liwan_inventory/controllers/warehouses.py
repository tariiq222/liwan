# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_READ
from odoo.addons.liwan_inventory.serializers.common import dump_page
from odoo.addons.liwan_inventory.serializers.parsing import parse_list_args
from odoo.addons.liwan_inventory.serializers.warehouse import dump_warehouse


class InventoryWarehousesController(http.Controller):
    """The warehouses of the working company. Read only: the application creates, renames and archives none."""

    @http.route('/api/v1/inventory/warehouses', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_warehouses(self, **_):
        limit, offset = parse_list_args(request.httprequest.args, ())
        warehouses, total = request.env['liwan.inventory.warehouse.service']._liwan_list(limit, offset)
        return dump_page(warehouses, total, dump_warehouse)

    @http.route('/api/v1/inventory/warehouses/<int:warehouse_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def get_warehouse(self, warehouse_id, **_):
        return dump_warehouse(request.env['liwan.inventory.warehouse.service']._liwan_warehouse(warehouse_id))
