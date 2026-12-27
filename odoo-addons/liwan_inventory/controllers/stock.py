# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE, STOCK_READ
from odoo.addons.liwan_inventory.serializers.common import dump_page, dump_product_ref
from odoo.addons.liwan_inventory.serializers.move import LIST_ARGS as MOVE_ARGS
from odoo.addons.liwan_inventory.serializers.move import dump_move, parse_move_filters
from odoo.addons.liwan_inventory.serializers.parsing import parse_list_args
from odoo.addons.liwan_inventory.serializers.stock import (
    LIST_ARGS,
    dump_product_stock,
    dump_stock_row,
    parse_stock_filters,
)


def _service():
    return request.env['liwan.inventory.stock.service']


class InventoryStockController(http.Controller):
    """Stock on hand and the move ledger of the working company."""

    @http.route('/api/v1/inventory/products/pick', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_MANAGE)
    def pick_products(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, {'q'})
        products, total = _service()._liwan_product_choices((args.get('q') or '').strip(), limit, offset)
        return dump_page(products, total, dump_product_ref)

    @http.route('/api/v1/inventory/stock', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_stock(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, LIST_ARGS)
        rows, total = _service()._liwan_stock_page(parse_stock_filters(args), limit, offset)
        return dump_page(rows, total, dump_stock_row)

    @http.route('/api/v1/inventory/stock/products/<int:product_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def get_product_stock(self, product_id, **_):
        return dump_product_stock(*_service()._liwan_product_stock(product_id))

    @http.route('/api/v1/inventory/moves', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_moves(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, MOVE_ARGS)
        service = _service()
        moves, total = service._liwan_moves(parse_move_filters(args), limit, offset)
        return dump_page(moves, total, lambda move: dump_move(service, move))
