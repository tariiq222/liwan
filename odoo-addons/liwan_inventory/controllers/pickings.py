# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE, STOCK_READ
from odoo.addons.liwan_inventory.serializers.common import dump_page
from odoo.addons.liwan_inventory.serializers.parsing import (
    parse_list_args,
    refuse_unknown,
)
from odoo.addons.liwan_inventory.serializers.picking import (
    LIST_ARGS,
    dump_picking,
    dump_picking_detail,
    parse_picking_create,
    parse_picking_filters,
    parse_picking_patch,
    parse_validate,
)


def _service():
    return request.env['liwan.inventory.picking.service']


def _detail(picking):
    return dump_picking_detail(_service(), picking)


class InventoryPickingsController(http.Controller):
    """Pickings: receipts, deliveries and internal transfers, read, and moved through their states here."""

    @http.route('/api/v1/inventory/pickings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_pickings(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, LIST_ARGS)
        service = _service()
        pickings, total = service._liwan_list(parse_picking_filters(args), limit, offset)
        return dump_page(pickings, total, lambda picking: dump_picking(service, picking))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def get_picking(self, picking_id, **_):
        return _detail(_service()._liwan_picking(picking_id))

    @http.route('/api/v1/inventory/pickings', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def create_picking(self, **payload):
        return _detail(_service()._liwan_create(parse_picking_create(payload)))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def update_picking(self, picking_id, **payload):
        return _detail(_service()._liwan_update(picking_id, parse_picking_patch(payload)))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>/confirm', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def confirm_picking(self, picking_id, **payload):
        refuse_unknown(payload, ())
        return _detail(_service()._liwan_confirm(picking_id))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>/reserve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def reserve_picking(self, picking_id, **payload):
        refuse_unknown(payload, ())
        return _detail(_service()._liwan_reserve(picking_id))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def cancel_picking(self, picking_id, **payload):
        refuse_unknown(payload, ())
        return _detail(_service()._liwan_cancel(picking_id))

    @http.route('/api/v1/inventory/pickings/<int:picking_id>/validate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def validate_picking(self, picking_id, **payload):
        return _detail(_service()._liwan_validate(picking_id, parse_validate(payload)))
