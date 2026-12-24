# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request
from odoo.tools import consteq

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    error_response,
    parse_positive_int,
    requires_feature,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.controllers.hooks import refusing_self
from odoo.addons.liwan_payments.models.payer_service import CheckoutOpen, PaidMeanwhile
from odoo.addons.liwan_payments.serializers.payer import (
    dump_payable_invoice,
    dump_payable_order,
)
from odoo.addons.portal.controllers.portal import CustomerPortal

FEATURE = 'payments.enabled'
START_FIELDS = {'access_token', 'provider_id', 'payment_method_id'}
MAX_TOKEN_LENGTH = 128
# No record id is longer; ``int`` itself raises on a very long digit string.
MAX_ID_LENGTH = 19
INVOICE = 'account.move'
ORDER = 'sale.order'


def _document_for(model, document_id, token):
    """The payable document behind a valid access token; every other case is the same 404.

    The stock portal check returns the document elevated; it skips the token for a caller who may
    read the document anyway, so the token is always compared here too, in constant time. A
    missing document, a wrong token and a document no pay link may name (a draft invoice, a
    refund, an order not paid online) are indistinguishable.
    """
    # ``isascii``: the constant-time comparison raises on any other string, and only for a record that exists.
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH or not token.isascii():
        raise MissingError(request.env._("Record does not exist"))
    try:
        document = CustomerPortal()._document_check_access(model, document_id, access_token=token)
    except (MissingError, AccessError):
        raise MissingError(request.env._("Record does not exist")) from None
    if not consteq(document.access_token or '', token) or not document._liwan_is_pay_document():
        raise MissingError(request.env._("Record does not exist"))
    return document


def reject_unknown_fields(payload, accepted):
    unknown = set(payload) - accepted
    if unknown:
        # A lone surrogate in the name could not be encoded into the answer.
        field = sorted(unknown)[0].encode(errors='replace').decode()
        raise ApiError(422, 'unknown_field', f"field {field!r} is not accepted", field=field)


def parse_id(payload, field):
    value = payload.get(field)
    if isinstance(value, str) and len(value) > MAX_ID_LENGTH:
        raise ApiError(422, 'invalid', f'{field} must be an integer', field=field)
    return parse_positive_int(value, field)


def start_payment(document, payload, statement=None):
    """Start a payment of what ``document`` asks now with the gateway and method ``payload`` names: the redirect answer.

    The caller has verified the access token that opens ``document`` and refused unknown fields. An invoice opened from
    ``statement`` is charged less the customer's credit; one the credit covers has nothing to pay.
    """
    provider_id = parse_id(payload, 'provider_id')
    method_id = parse_id(payload, 'payment_method_id')
    payer = request.env['liwan.payments.payer']
    covered = statement and document.currency_id.is_zero(payer._liwan_amount_to_pay(document, statement))
    if covered or payer._liwan_status(document) != 'payable':
        raise ApiError(409, 'not_payable', "nothing needs to be paid now")
    try:
        redirect = payer._liwan_start(document, provider_id, method_id, statement)
    except CheckoutOpen as error:
        raise ApiError(409, 'payment_in_progress', str(error)) from error
    except PaidMeanwhile:
        # Returned, not raised: the earlier payment just recorded must be kept (see ``refusal_response``).
        return error_response(409, 'not_payable', "nothing needs to be paid now")
    except LiwanAccessRule:
        # A read-only branch takes no new payment: api_handler answers its own 403 with the Arabic message.
        raise
    except UserError as error:
        raise ApiError(422, 'payment_unavailable', str(error)) from error
    return {'redirect': redirect}


class PayerController(http.Controller):
    """The anonymous payer's routes, under the public namespace: no session, a token per document."""

    @http.route(
        '/api/v1/public/payments/invoices/<int:document_id>', type='json2', auth='public', methods=['GET'],
        readonly=True, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='read')
    def get_invoice(self, document_id, **_):
        return self._summary(INVOICE, document_id, dump_payable_invoice)

    @http.route(
        '/api/v1/public/payments/orders/<int:document_id>', type='json2', auth='public', methods=['GET'],
        readonly=True, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='read')
    def get_order(self, document_id, **_):
        return self._summary(ORDER, document_id, dump_payable_order)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/invoices/<int:document_id>/transactions', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def start_invoice_payment(self, document_id, **payload):
        return self._start(INVOICE, document_id, payload)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/orders/<int:document_id>/transactions', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def start_order_payment(self, document_id, **payload):
        return self._start(ORDER, document_id, payload)

    @staticmethod
    def _summary(model, document_id, dump):
        document = _document_for(model, document_id, request.httprequest.args.get('access_token'))
        payer = request.env['liwan.payments.payer']
        status = payer._liwan_status(document)
        return dump(document, status, payer._liwan_options(document) if status == 'payable' else [])

    @staticmethod
    def _start(model, document_id, payload):
        reject_unknown_fields(payload, START_FIELDS)
        return start_payment(_document_for(model, document_id, payload.get('access_token')), payload)
