# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import content_disposition, request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_purchase.models.access_service import (
    ORDERS_MANAGE,
    READ,
    RECEIPTS_MANAGE,
)
from odoo.addons.liwan_purchase.models.purchase_order_service import PDF_LANGUAGES
from odoo.addons.liwan_purchase.serializers.orders import (
    dump_order,
    dump_orders,
    parse_action,
    parse_order_create,
    parse_order_filters,
    parse_order_patch,
    parse_receive,
)

DEFAULT_PDF_LANGUAGE = 'ar'


def _service():
    return request.env['liwan.purchase.order.service']


def _detail(order):
    return dump_order(order, request.env.user)


class PurchaseOrdersController(http.Controller):

    @http.route('/api/v1/purchase/orders', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('purchase.enabled', operation='read')
    @requires_capability(READ)
    def list_orders(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        orders, total = _service()._liwan_list(parse_order_filters(args, request.env['purchase.order']), limit, offset)
        return {'items': dump_orders(orders), 'total': total}

    @http.route('/api/v1/purchase/orders/<int:order_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('purchase.enabled', operation='read')
    @requires_capability(READ)
    def get_order(self, order_id, **_):
        return _detail(_service()._liwan_order(order_id))

    @http.route('/api/v1/purchase/orders/<int:order_id>/pdf', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('purchase.enabled', operation='read')
    @requires_capability(READ)
    def order_pdf(self, order_id, **_):
        """The bilingual purchase order report of a readable order (``?lang=ar|en``), rendered as the caller.

        A file download is not JSON, so the route is ``type='http'``; ``api_handler`` still answers every refusal with
        the JSON error shape.
        """
        language = request.httprequest.args.get('lang', DEFAULT_PDF_LANGUAGE)
        if language not in PDF_LANGUAGES:
            raise ApiError(422, 'invalid', f'lang must be one of {PDF_LANGUAGES}', field='lang')
        service = _service()
        order = service._liwan_order(order_id)
        return request.make_response(service._liwan_pdf(order, language), headers=[
            ('Content-Type', 'application/pdf'),
            ('Content-Disposition', content_disposition(service._liwan_filename(order))),
        ])

    @http.route('/api/v1/purchase/orders', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def create_order(self, **payload):
        return _detail(_service()._liwan_create(parse_order_create(payload)))

    @http.route('/api/v1/purchase/orders/<int:order_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def update_order(self, order_id, **payload):
        return _detail(_service()._liwan_update(order_id, parse_order_patch(payload)))

    @http.route('/api/v1/purchase/orders/<int:order_id>/confirm', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def confirm_order(self, order_id, **payload):
        return _detail(_service()._liwan_confirm(order_id, parse_action(payload)))

    @http.route('/api/v1/purchase/orders/<int:order_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(ORDERS_MANAGE)
    def cancel_order(self, order_id, **payload):
        return _detail(_service()._liwan_cancel(order_id, parse_action(payload)))

    @http.route('/api/v1/purchase/orders/<int:order_id>/receive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('purchase.enabled', operation='write')
    @requires_capability(RECEIPTS_MANAGE)
    def receive_order(self, order_id, **payload):
        entries, revision = parse_receive(payload)
        return _detail(request.env['liwan.purchase.receipt.service']._liwan_receive(order_id, entries, revision))
