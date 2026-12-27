# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The subscription terms of one quotation, and the signed quotation of one subscription. Every route needs both features and
the capabilities of both applications, and each record is found under the rules of its own."""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_visible_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_sales.controllers.orders import _visible_orders
from odoo.addons.liwan_sales.controllers.pdf_response import pdf_response
from odoo.addons.liwan_sales_subscriptions.serializers.subscription_terms import (
    dump_contract,
    dump_order_subscription,
    parse_terms,
)
from odoo.addons.liwan_subscriptions.serializers.parsing import refuse_unknown

FEATURES = ('sales.enabled', 'subscriptions.enabled')
READ = ('sales.read', 'subscriptions.read')
MANAGE = ('sales.quotations.manage', 'subscriptions.manage')
TERMS = '/api/v1/sales/orders/<int:order_id>/subscription'
CONTRACT = '/api/v1/subscriptions/<int:subscription_id>/contract'


def _contract(subscription_id):
    """The order that opened the subscription ``subscription_id``, for a caller who reads both, else 404."""
    subscription = get_visible_record('liwan.subscription', subscription_id)
    orders, domain = _visible_orders([('liwan_subscription_id', '=', subscription.id)], company=subscription.company_id)
    order = orders.search(domain, limit=1)
    if not order:
        raise ApiError(404, 'not_found', 'this subscription has no contract')
    return order


class SubscriptionDealsController(http.Controller):

    @http.route(TERMS, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READ)
    def get_terms(self, order_id, **_):
        return dump_order_subscription(request.env['liwan.sales.service']._liwan_order(order_id))

    @http.route(TERMS, type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability(*MANAGE)
    def set_terms(self, order_id, **payload):
        service = request.env['liwan.sales.service']
        return dump_order_subscription(service._liwan_set_subscription_terms(order_id, parse_terms(payload)))

    @http.route(TERMS, type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability(*MANAGE)
    def clear_terms(self, order_id, **payload):
        refuse_unknown(payload, ())
        return dump_order_subscription(request.env['liwan.sales.service']._liwan_clear_subscription_terms(order_id))

    @http.route(CONTRACT, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READ)
    def get_contract(self, subscription_id, **_):
        return dump_contract(_contract(subscription_id))

    @http.route(f'{CONTRACT}/pdf', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READ)
    def contract_pdf(self, subscription_id, **_):
        order = _contract(subscription_id)
        return pdf_response(order, request.env['liwan.sales.document']._liwan_pdf(order, signed=bool(order.signature)))
