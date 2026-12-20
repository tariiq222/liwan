# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE, STOCK_READ
from odoo.addons.liwan_inventory.serializers.adjustment import (
    LIST_ARGS,
    dump_adjustment,
    parse_adjustment_create,
    parse_adjustment_filters,
)
from odoo.addons.liwan_inventory.serializers.common import dump_page
from odoo.addons.liwan_inventory.serializers.parsing import parse_list_args


def _service():
    return request.env['liwan.inventory.adjustment.service']


class InventoryAdjustmentsController(http.Controller):
    """Stock counts: the lines they applied, and a new count that applies at once."""

    @http.route('/api/v1/inventory/adjustments', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_adjustments(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, LIST_ARGS)
        rows, total = _service()._liwan_list(parse_adjustment_filters(args), limit, offset)
        return dump_page(rows, total, dump_adjustment)

    @http.route('/api/v1/inventory/adjustments', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def create_adjustment(self, **payload):
        rows = _service()._liwan_create(parse_adjustment_create(payload))
        return dump_page(rows, len(rows), dump_adjustment)
