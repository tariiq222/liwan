# Part of Odoo. See LICENSE file for full copyright and licensing details.
import functools

from odoo import http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_bool_arg,
    parse_page,
    requires_feature,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.controllers.hooks import refusing_self
from odoo.addons.liwan_payments.controllers.payer import (
    FEATURE,
    START_FIELDS,
    reject_unknown_fields,
    start_payment,
)
from odoo.addons.liwan_payments.models.payer_service import CheckoutOpen
from odoo.addons.liwan_payments.models.statement_service import MAX_RECORD_ID
from odoo.addons.liwan_payments.serializers.statement import (
    dump_statement,
    dump_statement_invoice,
    dump_statement_payable,
    dump_statement_payment,
)

PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 100
SETTLE_FIELDS = {'access_token'}


def uniform_refusal(route):
    """Answer every refused access of a statement route with the one 404 of an unknown link.

    Placed between ``api_handler`` and ``requires_feature``: a switched-off feature or a closed tenant then looks the same as
    a link that does not exist. What the holder of a valid link is told (``ApiError``: 409, 422, 429) passes unchanged.
    """
    @functools.wraps(route)
    def wrapper(*args, **kwargs):
        try:
            return route(*args, **kwargs)
        except (AccessError, MissingError) as error:
            raise MissingError(request.env._("Record does not exist")) from error
    return wrapper


def open_statement(statement_id, token, gateway=False):
    """The statement a valid link opens, elevated, once the request is counted against the link's budgets.

    Only a request that proves the token is counted, so nobody else can spend the budget of a link.
    """
    service = request.env['liwan.payments.service']
    statement = service._liwan_statement_open(statement_id, token)
    if not service._liwan_statement_count(statement, gateway=gateway):
        raise ApiError(429, 'rate_limited', "too many requests for this link; wait a minute")
    return statement


def _page():
    limit, offset = parse_page(request.httprequest.args, default=PAGE_LIMIT, maximum=MAX_PAGE_LIMIT)
    # A larger offset is past every record, and would overflow the database's own type.
    return limit, min(offset, MAX_RECORD_ID)


class StatementController(http.Controller):
    """The statement portal of one customer: no session, the secret token of the customer's link.

    The reads are read/write routes because each one counts itself (``_liwan_statement_count``). The card routes of the
    same link are in ``cards.py``.
    """

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>', type='json2', auth='public', methods=['GET'],
        readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='read')
    def get_statement(self, statement_id, **_):
        statement = self._opened(statement_id)
        service = request.env['liwan.payments.service']
        return dump_statement(
            statement, service._liwan_statement_account(statement), service._liwan_statement_cards(statement),
            service._liwan_statement_card_provider(statement),
        )

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/invoices', type='json2', auth='public', methods=['GET'],
        readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='read')
    def list_statement_invoices(self, statement_id, **_):
        statement = self._opened(statement_id)
        limit, offset = _page()
        service = request.env['liwan.payments.service']
        invoices, total = service._liwan_statement_invoices(
            statement, parse_bool_arg(request.httprequest.args, 'open'), limit, offset,
        )
        account = service._liwan_statement_account(statement)
        items = [dump_statement_invoice(invoice, service._liwan_statement_status(invoice, account), account) for invoice in invoices]
        return {'items': items, 'total': total}

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/invoices/<int:invoice_id>', type='json2', auth='public',
        methods=['GET'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='read')
    def get_statement_invoice(self, statement_id, invoice_id, **_):
        statement = self._opened(statement_id)
        service = request.env['liwan.payments.service']
        invoice = service._liwan_statement_invoice(statement, invoice_id)
        account = service._liwan_statement_account(statement)
        status = service._liwan_statement_status(invoice, account)
        options = request.env['liwan.payments.payer']._liwan_options(invoice, account.due_on(invoice)) if status == 'payable' else []
        settled = service._liwan_statement_settled_transactions(statement, invoice)
        settleable = bool(service._liwan_statement_settlement(statement, invoice, account))
        return dump_statement_payable(invoice, status, account, options, settled, settleable)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/invoices/<int:invoice_id>/transactions', type='json2',
        auth='public', methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='write')
    def start_statement_payment(self, statement_id, invoice_id, **payload):
        statement = open_statement(statement_id, payload.get('access_token'), gateway=True)
        reject_unknown_fields(payload, START_FIELDS)
        invoice = request.env['liwan.payments.service']._liwan_statement_invoice(statement, invoice_id)
        try:
            return start_payment(invoice, payload, statement)
        except LiwanAccessRule as error:
            # A read-only branch takes no new payment; the link itself is valid, so this is not the 404 of an unknown one.
            raise ApiError(422, 'payment_unavailable', error.message) from error

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/invoices/<int:invoice_id>/settlement', type='json2',
        auth='public', methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='write')
    def settle_statement_invoice(self, statement_id, invoice_id, **payload):
        """Close an invoice the customer's credit covers, with that credit; nothing is charged."""
        # The gateway budget: an earlier checkout of the invoice is released at its gateway first.
        statement = open_statement(statement_id, payload.get('access_token'), gateway=True)
        reject_unknown_fields(payload, SETTLE_FIELDS)
        service = request.env['liwan.payments.service']
        invoice = service._liwan_statement_invoice(statement, invoice_id)
        try:
            request.env['liwan.payments.payer']._liwan_settle(invoice, statement)
        except CheckoutOpen as error:
            raise ApiError(409, 'payment_in_progress', str(error)) from error
        except LiwanAccessRule as error:
            # As for a start: a read-only branch takes no change, and the link itself is valid.
            raise ApiError(422, 'payment_unavailable', error.message) from error
        except UserError as error:
            # The credit does not close it, or the ledger refused; the text may name a document, so it is not repeated.
            raise ApiError(409, 'credit_unavailable', "the credit cannot close this invoice now") from error
        return {'status': service._liwan_statement_status(invoice, service._liwan_statement_account(statement))}

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/payments', type='json2', auth='public', methods=['GET'],
        readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='read')
    def list_statement_payments(self, statement_id, **_):
        statement = self._opened(statement_id)
        service = request.env['liwan.payments.service']
        payments, total = service._liwan_statement_payments(statement, *_page())
        own_invoices = service._liwan_statement_paid_invoices(statement, payments)
        return {'items': [dump_statement_payment(payment, own_invoices) for payment in payments], 'total': total}

    @staticmethod
    def _opened(statement_id):
        return open_statement(statement_id, request.httprequest.args.get('access_token'))
