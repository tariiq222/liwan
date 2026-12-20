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
from odoo.addons.liwan_inventory.serializers.location import (
    LIST_ARGS,
    dump_location,
    parse_location_create,
    parse_location_filters,
    parse_location_patch,
)
from odoo.addons.liwan_inventory.serializers.parsing import (
    parse_list_args,
    refuse_unknown,
)


def _service():
    return request.env['liwan.inventory.location.service']


class InventoryLocationsController(http.Controller):

    @http.route('/api/v1/inventory/locations', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_locations(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, LIST_ARGS)
        locations, total = _service()._liwan_list(parse_location_filters(args), limit, offset)
        return dump_page(locations, total, dump_location)

    @http.route('/api/v1/inventory/locations/<int:location_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def get_location(self, location_id, **_):
        return dump_location(_service()._liwan_location(location_id))

    @http.route('/api/v1/inventory/locations', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def create_location(self, **payload):
        return dump_location(_service()._liwan_create(parse_location_create(payload)))

    @http.route('/api/v1/inventory/locations/<int:location_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def update_location(self, location_id, **payload):
        return dump_location(_service()._liwan_update(location_id, parse_location_patch(payload)))

    @http.route('/api/v1/inventory/locations/<int:location_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def archive_location(self, location_id, **payload):
        refuse_unknown(payload, ())
        return dump_location(_service()._liwan_archive(location_id))

    @http.route('/api/v1/inventory/locations/<int:location_id>/restore', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def restore_location(self, location_id, **payload):
        refuse_unknown(payload, ())
        return dump_location(_service()._liwan_restore(location_id))
