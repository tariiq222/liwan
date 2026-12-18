# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_feature,
)
from odoo.addons.liwan_inventory.serializers.inventory_record import dump_records


class InventoryRecordController(http.Controller):

    @http.route('/api/v1/inventory/records', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', operation='read')
    def list_records(self, **_):
        service = request.env['liwan.access.service']
        if not service._liwan_has_capability(request.env.user, 'inventory.records.read'):
            raise ApiError(403, 'forbidden', 'inventory.records.read capability is required')
        limit, offset = parse_page(request.httprequest.args)
        Record = request.env['liwan.inventory.record']
        domain = [('company_id', '=', request.env.company.id)]
        records = Record.search(domain, limit=limit, offset=offset)
        return {'items': dump_records(records), 'total': Record.search_count(domain)}
