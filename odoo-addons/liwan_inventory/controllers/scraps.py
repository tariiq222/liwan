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
from odoo.addons.liwan_inventory.serializers.parsing import parse_list_args
from odoo.addons.liwan_inventory.serializers.scrap import (
    LIST_ARGS,
    dump_scrap,
    parse_scrap_create,
    parse_scrap_filters,
)


def _service():
    return request.env['liwan.inventory.scrap.service']


class InventoryScrapsController(http.Controller):

    @http.route('/api/v1/inventory/scraps', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    @requires_capability(STOCK_READ)
    def list_scraps(self, **_):
        args = request.httprequest.args
        limit, offset = parse_list_args(args, LIST_ARGS)
        scraps, total = _service()._liwan_list(parse_scrap_filters(args), limit, offset)
        return dump_page(scraps, total, dump_scrap)

    @http.route('/api/v1/inventory/scraps', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', operation='write')
    @requires_capability(STOCK_MANAGE)
    def create_scrap(self, **payload):
        return dump_scrap(_service()._liwan_create(parse_scrap_create(payload)))
