# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_bool_arg,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_sales.controllers.pdf_response import pdf_response
from odoo.addons.liwan_sales.models.access_service import (
    DOCUMENTS_ASSIGN,
    ORDERS_CONFIRM,
    QUOTATIONS_MANAGE,
    READ,
)
from odoo.addons.liwan_sales.models.sale_order import collect_confirm_warnings
from odoo.addons.liwan_sales.serializers.order import (
    dump_order,
    dump_orders,
    dump_salespeople,
    parse_assign_body,
    parse_order_body,
    parse_order_filters,
)
from odoo.addons.liwan_sales.serializers.parsing import refuse_unknown

MAX_SALESPEOPLE = 50


def _visible_orders(extra=(), company=None):
    """The orders the caller reads in ``company`` (default: the working one), narrowed by ``extra``.

    A bridge that acts on a record of another company passes that company, so the answer is the visibility of the
    company that owns the record, never the one the session happens to work in.
    """
    orders = request.env['sale.order']
    visibility = request.env['liwan.sales.visibility']
    if company:
        orders, visibility = orders.with_company(company), visibility.with_company(company)
    return orders, [*visibility._liwan_domain(request.env.user), *extra]


def _service():
    return request.env['liwan.sales.service']


def _detail(order):
    return dump_order(order, request.env.user)


class SalesOrdersController(http.Controller):

    @http.route('/api/v1/sales/orders', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('sales.enabled', operation='read')
    @requires_capability(READ)
    def list_orders(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        extra = parse_order_filters(args)
        if parse_bool_arg(args, 'mine'):
            extra.append(('user_id', '=', request.env.user.id))
        orders, domain = _visible_orders(extra)
        found = orders.search(domain, order='date_order desc, id desc', limit=limit, offset=offset)
        return {'items': dump_orders(found), 'total': orders.search_count(domain)}

    @http.route('/api/v1/sales/orders/<int:order_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('sales.enabled', operation='read')
    @requires_capability(READ)
    def get_order(self, order_id, **_):
        return _detail(_service()._liwan_order(order_id))

    @http.route('/api/v1/sales/orders/<int:order_id>/pdf', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('sales.enabled', operation='read')
    @requires_capability(READ)
    def order_pdf(self, order_id, **_):
        """The stock quotation report of a readable order, rendered in the caller's own environment.

        A file download is not JSON, so the route is ``type='http'``; ``api_handler`` still answers every refusal with
        the JSON error shape.
        """
        order = _service()._liwan_order(order_id)
        return pdf_response(order, request.env['liwan.sales.document']._liwan_pdf(order))

    @http.route('/api/v1/sales/orders', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE)
    def create_order(self, **payload):
        return _detail(_service()._liwan_create(parse_order_body(payload, True)))

    @http.route('/api/v1/sales/orders/<int:order_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE)
    def update_order(self, order_id, **payload):
        return _detail(_service()._liwan_update(order_id, parse_order_body(payload, False)))

    @http.route('/api/v1/sales/orders/<int:order_id>/send', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE)
    def send_order(self, order_id, **_):
        return _detail(_service()._liwan_send(order_id))

    @http.route('/api/v1/sales/orders/<int:order_id>/share-link', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE)
    def share_link(self, order_id, **payload):
        """The customer's public quotation path with its access token, ready to copy without mailing."""
        refuse_unknown(payload, ())
        return {'path': _service()._liwan_share_link(order_id)}

    @http.route([
        '/api/v1/sales/orders/<int:order_id>/confirm',
        '/api/v1/sales/orders/<int:order_id>/reopen',
        '/api/v1/sales/orders/<int:order_id>/lock',
        '/api/v1/sales/orders/<int:order_id>/unlock',
    ], type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(ORDERS_CONFIRM)
    def move_order(self, order_id, **_):
        action = request.httprequest.path.rsplit('/', 1)[1]
        if action == 'confirm':
            with collect_confirm_warnings(request.env, order_id) as warnings:
                order = _service()._liwan_transition(order_id, action)
            return {**_detail(order), 'warnings': warnings}
        return _detail(_service()._liwan_transition(order_id, action))

    @http.route('/api/v1/sales/orders/<int:order_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE, ORDERS_CONFIRM, match='any')
    def cancel_order(self, order_id, **_):
        return _detail(_service()._liwan_transition(order_id, 'cancel'))

    @http.route('/api/v1/sales/orders/<int:order_id>/duplicate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(QUOTATIONS_MANAGE)
    def duplicate_order(self, order_id, **_):
        return _detail(_service()._liwan_duplicate(order_id))

    @http.route('/api/v1/sales/orders/<int:order_id>/assign', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('sales.enabled', operation='write')
    @requires_capability(DOCUMENTS_ASSIGN)
    def assign_order(self, order_id, **payload):
        return _detail(_service()._liwan_assign(order_id, parse_assign_body(payload)))

    @http.route('/api/v1/sales/salespeople', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('sales.enabled', operation='read')
    @requires_capability(DOCUMENTS_ASSIGN)
    def list_salespeople(self, **_):
        """The people an order can be assigned to, as a person picker reads them.

        A bare array of ``{id, name, user_id}`` matched by ``q`` and capped at ``MAX_SALESPEOPLE``, like
        ``/api/v1/people`` and ``/api/v1/crm/agents``: the picker searches as the user types and never pages, so
        this is not an ``{items, total}`` list.
        """
        people = _service()._liwan_salespeople(request.env.company, (request.httprequest.args.get('q') or '').strip())
        return dump_salespeople(people[:MAX_SALESPEOPLE])
