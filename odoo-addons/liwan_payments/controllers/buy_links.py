# Part of Odoo. See LICENSE file for full copyright and licensing details.
import functools

from odoo import fields, http
from odoo.exceptions import AccessError, LockError, MissingError, ValidationError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    error_response,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.controllers.payer import FEATURE, reject_unknown_fields
from odoo.addons.liwan_payments.models.access_service import (
    LINKS_MANAGE,
    SETTINGS_MANAGE,
)
from odoo.addons.liwan_payments.models.buy_link import (
    BuyLinkConflict,
    SellerNotReady,
)
from odoo.addons.liwan_payments.models.buy_verification import BuyVerificationRefused
from odoo.addons.liwan_payments.models.order_service import (
    InvoicingRefused,
    NoGateway,
    NotInvoiceable,
    NotPayable,
    OrderHeld,
)
from odoo.addons.liwan_payments.serializers.buy_link import (
    dump_buy_link,
    parse_buy_link,
)

# The refusals about how the tenant is set up: their texts are for staff, and no entry of a buyer would change them.
SETUP_REFUSALS = (InvoicingRefused, NoGateway, NotInvoiceable, SellerNotReady)


def no_store(method):
    @functools.wraps(method)
    def wrapped(*args, **kwargs):
        result = method(*args, **kwargs)
        response = request.make_json_response(result) if isinstance(result, dict) else result
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response
    return wrapped


def answers_buyer(method):
    """Answer a buyer that the link is unavailable where staff would read what the tenant has to set up."""
    @functools.wraps(method)
    def wrapped(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except SETUP_REFUSALS as error:
            raise request.env['liwan.payments.buy.link']._liwan_unavailable() from error
    return wrapped


def public_link(payload, fields):
    reject_unknown_fields(payload, {'access_token'} | fields)
    return request.env['liwan.payments.buy.link']._liwan_open(payload.get('access_token'), payload.get('quote_token'))


class BuyLinksController(http.Controller):
    @http.route('/api/v1/payments/buy-links', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='read')
    @requires_capability(LINKS_MANAGE, SETTINGS_MANAGE, match='all')
    def list_links(self, **_):
        links = request.env['liwan.payments.buy.link']._liwan_merchant()
        limit, offset = parse_page(request.httprequest.args)
        domain = [('company_id', '=', request.env.company.id)]
        visible = links.search(domain, order='id desc').filtered(self._visible_link)
        return {'items': [dump_buy_link(link) for link in visible[offset:offset + limit]], 'total': len(visible)}

    @staticmethod
    def _visible_link(link):
        service = request.env['liwan.payments.service']
        try:
            service._liwan_buy_product(link.product_id.product_tmpl_id.id)
            if link.partner_id:
                service._liwan_buy_customer(link.partner_id.id)
        except (MissingError, AccessError, ValidationError, LiwanAccessRule):
            return False
        return True

    @http.route('/api/v1/payments/buy-links/options', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='read')
    @requires_capability(LINKS_MANAGE, SETTINGS_MANAGE, match='all')
    def options(self, **_):
        request.env['liwan.payments.buy.link']._liwan_merchant()
        args = request.httprequest.args
        limit, offset = parse_page(args)
        query, kind = args.get('q', ''), args.get('kind')
        if not isinstance(query, str) or len(query) > 200 or '\x00' in query:
            raise ApiError(422, 'invalid', 'Invalid search query.', field='q')
        service = request.env['liwan.payments.service']
        if kind == 'product':
            rows, total = service._liwan_buy_product_options(query, limit, offset)
        elif kind == 'customer':
            rows, total = service._liwan_buy_customer_options(query, limit, offset)
        else:
            raise ApiError(422, 'invalid', 'Choose product or customer.', field='kind')
        return {'items': [{'id': row.id, 'name': row.name} for row in rows], 'total': total}

    @http.route('/api/v1/payments/buy-links', type='json2', auth='user', methods=['POST'], readonly=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @requires_capability(LINKS_MANAGE, SETTINGS_MANAGE, match='all')
    def issue(self, **payload):
        model = request.env['liwan.payments.buy.link']
        model._liwan_merchant()
        values = parse_buy_link(payload)
        service = request.env['liwan.payments.service']
        product = service._liwan_buy_product(values['product_id'])
        partner = service._liwan_buy_customer(values['customer_id']) if values['customer_id'] else request.env['res.partner']
        link, path = model._liwan_issue_buy_link(product, partner, values['min_quantity'], values['max_quantity'], values['expires_at'])
        return {'link': dump_buy_link(link), 'path': path}

    @http.route('/api/v1/payments/buy-links/<int:link_id>/revoke', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @requires_capability(LINKS_MANAGE, SETTINGS_MANAGE, match='all')
    def revoke(self, link_id, **payload):
        reject_unknown_fields(payload, set())
        links = request.env['liwan.payments.buy.link']._liwan_merchant()
        link = links.search([('id', '=', link_id), ('company_id', '=', request.env.company.id)], limit=1)
        if not link or not self._visible_link(link):
            raise MissingError(request.env._('Record does not exist'))
        try:
            link.lock_for_update(allow_referencing=True)
            link.invalidate_recordset()
            if not link.revoked_at:
                link.revoked_at = fields.Datetime.now()
        except LockError as error:
            raise ApiError(409, 'conflict', str(error)) from error
        return dump_buy_link(link)

    @http.route('/api/v1/public/payments/buy-links/preview', type='json2', auth='public', methods=['POST'], readonly=True, save_session=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='read')
    @answers_buyer
    def preview(self, **payload):
        link = public_link(payload, set())
        return {'product_name': link.product_id.name, 'min_quantity': link.min_quantity, 'max_quantity': link.max_quantity,
                'expires_at': iso(link.expires_at), 'customer_bound': bool(link.partner_id)}

    @http.route('/api/v1/public/payments/buy-links/challenge', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @answers_buyer
    def challenge(self, **payload):
        link = public_link(payload, {'email'})
        return link.env['liwan.payments.buy.verification']._liwan_challenge(link, payload.get('email'))

    @http.route('/api/v1/public/payments/buy-links/verify', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @answers_buyer
    def verify(self, **payload):
        link = public_link(payload, {'challenge_id', 'code'})
        result = link.env['liwan.payments.buy.verification']._liwan_verify(link, payload.get('challenge_id'), payload.get('code'))
        if isinstance(result, BuyVerificationRefused):
            return error_response(result.status, result.code, result.message)
        return result

    @http.route('/api/v1/public/payments/buy-links/quote', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @answers_buyer
    def quote(self, **payload):
        link = public_link(payload, {'buyer_token', 'quantity'})
        try:
            return link._liwan_quote(payload.get('buyer_token'), payload.get('quantity'))
        except BuyLinkConflict as error:
            raise ApiError(409, 'conflict', str(error), details={'reason': error.reason}) from error

    @http.route('/api/v1/public/payments/buy-links/order', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @no_store
    @api_handler
    @requires_feature(FEATURE, 'payments.buy_links', operation='write')
    @answers_buyer
    def order(self, **payload):
        link = public_link(payload, {'buyer_token', 'quote_token', 'quantity'})
        try:
            result = link._liwan_order(payload.get('buyer_token'), payload.get('quote_token'), payload.get('quantity'))
            if isinstance(result, BuyLinkConflict):
                return error_response(409, 'conflict', str(result), details={'reason': result.reason})
            return result
        except BuyLinkConflict as error:
            raise ApiError(409, 'conflict', str(error), details={'reason': error.reason}) from error
        except (NotPayable, OrderHeld) as error:
            raise ApiError(422, 'payment_unavailable', str(error)) from error
