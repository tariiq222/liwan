# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_crm.serializers.sales_request import dump_sales_request


class LiwanCrmSalesRequestsController(http.Controller):
    @http.route('/api/v1/crm/sales-requests', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('crm.enabled', operation='read')
    @requires_capability('crm.leads.read', 'crm.leads.assign', match='all')
    def list_sales_requests(self, **_):
        limit, offset = parse_page(request.httprequest.args)
        rows = request.env['liwan.crm.sales.request']
        domain = [('company_id', '=', request.env.company.id), ('state', '=', 'review')]
        return {'items': [dump_sales_request(row) for row in rows.search(domain, limit=limit, offset=offset)],
                'total': rows.search_count(domain)}

    @http.route('/api/v1/crm/sales-requests/<int:request_id>/review', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('crm.enabled', operation='write')
    @requires_capability('crm.leads.read', 'crm.leads.assign', match='all')
    def review_sales_request(self, request_id, **body):
        if body:
            raise ApiError(422, 'invalid', 'this action takes no fields')
        row = request.env['liwan.crm.sales.request'].search([
            ('id', '=', request_id), ('company_id', '=', request.env.company.id), ('lead_id', '=', False),
        ], limit=1)
        if not row:
            raise ApiError(404, 'not_found', 'Record does not exist')
        row._liwan_review()
        return dump_sales_request(row)
