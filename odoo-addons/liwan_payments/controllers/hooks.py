# Part of Odoo. See LICENSE file for full copyright and licensing details.

import functools
import logging

from werkzeug.exceptions import HTTPException

from odoo import http
from odoo.http import request

from odoo.addons.liwan_payments.models.payment_transaction import PROCESSED, Collector
from odoo.addons.liwan_platform.models.read_only_guard import (
    INBOUND_EVENT_CONTEXT,
    INBOUND_EVENT_TOKEN,
)

KINDS = ('webhook', 'return')
# How long post-processing waits for a row another transaction holds before it is left to the retry cron.
POST_PROCESS_LOCK_TIMEOUT_MS = 3000
# Deeper than any notification Paymob sends, and far below where the stock controller's payload dump overflows.
MAX_NOTIFICATION_DEPTH = 32

_logger = logging.getLogger(__name__)

# The stock Paymob controller dumps each callback's whole payload at INFO: the redirect query on the return, and
# the notification object (card PAN, payer name, email, phone, address) on the webhook.
STOCK_PAYMOB_LOGGER = 'odoo.addons.payment_paymob.controllers.main'
STOCK_PAYLOAD_DUMPS = (
    'Handling redirection from Paymob with data:',
    'Notification received from Paymob with data:',
)


class StockPayloadDumpFilter(logging.Filter):
    """Drop the stock controller's two whole-payload dumps; every other record of that logger passes, at any level.

    The dump is recognised by its message prefix, so a stock upgrade that rewords it stops matching and the
    regression tests report the payload reaching the log again instead of the drop silently widening.
    """

    def filter(self, record):
        return not (isinstance(record.msg, str) and record.msg.startswith(STOCK_PAYLOAD_DUMPS))


# Installed once at import: the stock module logs with the module logger itself, never through its handlers only.
_stock_logger = logging.getLogger(STOCK_PAYMOB_LOGGER)
if not any(isinstance(existing, StockPayloadDumpFilter) for existing in _stock_logger.filters):
    _stock_logger.addFilter(StockPayloadDumpFilter())


def refusing_self(route):
    """Answer 422 to a request naming ``self``, which would collide with the controller before any handler runs."""
    @functools.wraps(route)
    def wrapper(controller, /, **params):
        if 'self' in params:
            return request.make_json_response({'code': 'invalid', 'message': "'self' is not accepted"}, status=422)
        return route(controller, **params)
    return wrapper


def _is_storable(value, depth=0):
    """Whether ``value`` is shallow enough to dump and holds only texts that can be signed and queried.

    A NUL is refused by the database and a lone surrogate by the UTF-8 encoding.
    """
    if isinstance(value, str):
        return '\x00' not in value and value == value.encode(errors='replace').decode()
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return True
    return depth < MAX_NOTIFICATION_DEPTH and all(_is_storable(item, depth + 1) for item in value)


def _is_paymob_notification(body):
    """Whether ``body`` has the objects and texts the stock Paymob webhook reads without checking."""
    notification = body.get('obj')
    if not isinstance(notification, dict):
        return False
    data, order, source = (notification.get(key) for key in ('data', 'order', 'source_data'))
    return (
        all(isinstance(part, dict) for part in (data, order, source))
        and all(isinstance(source.get(key), str) for key in ('pan', 'sub_type', 'type'))
        and isinstance(order.get('merchant_order_id'), str | None)
        and _is_storable(notification)
    )


def _is_moyasar_notification(body):
    """Whether ``body`` has the texts and flags the Moyasar webhook reads, before its secret is checked.

    A missing secret is left to the webhook, which refuses it as a wrong one. A payment that no hosted invoice
    started carries no ``invoice_id``; it is acknowledged and changes nothing.
    """
    payment = body.get('data')
    return (
        isinstance(body.get('secret_token'), str | None)
        and isinstance(body.get('type'), str)
        and isinstance(body.get('live'), bool)
        and isinstance(payment, dict)
        and isinstance(payment.get('id'), str) and bool(payment['id'])
        and (payment.get('invoice_id') is None or (isinstance(payment['invoice_id'], str) and bool(payment['invoice_id'])))
        and _is_storable(body)
    )


# The webhooks whose JSON body a gateway's controller reads without checking its shape, and the check for each.
NOTIFICATION_SHAPES = {
    ('paymob', 'webhook'): _is_paymob_notification,
    ('moyasar', 'webhook'): _is_moyasar_notification,
}


def _readable_params(code, kind, params):
    """Whether stock can query the parameters: no NUL, and a Paymob return naming a reference names its order."""
    if any('\x00' in value for value in params.values()):
        return False
    return (code, kind) != ('paymob', 'return') or 'order' in params or not params.get('merchant_order_id')


class GatewayCallbackController(http.Controller):
    """The gateway's server-to-server notification and the payer's return, relayed by Nuxt.

    The gateway calls its provider path (e.g. ``/payment/paymob/webhook``) on the tenant's host; the
    edge sends it to Nuxt, which relays it here unchanged (method, query, body, content type). The
    provider controller is reached through the routing map, so its signature check and ``_process``
    run as it wrote them, overrides included; no stock method body is copied. Moyasar has no stock
    module: its controller is LiwanOS's own (``moyasar.py``).
    There is no feature gate: a tenant that switches payments off still records the money that
    is already on its way, and so does a read-only branch (the context key lifts the branch fence for
    this request only).
    """

    @refusing_self
    @http.route(
        '/api/v1/public/payments/hooks/<string:code>/<string:kind>', type='http', auth='public',
        methods=['GET', 'POST'], csrf=False, save_session=False,
    )
    def gateway_callback(self, code, kind, **_):
        definition = request.env['liwan.payments.provider.registry']._liwan_provider_map().get(code)
        stock_path = definition and kind in KINDS and definition['routes'].get(kind)
        params = {**request.httprequest.args.to_dict(), **request.httprequest.form.to_dict()}
        # A signature is ASCII, and stock's constant-time comparison raises on any other string.
        if not stock_path or not params.get('hmac', '').isascii():
            return self._refusal(404, 'not_found', 'unknown gateway callback')
        if not (_readable_params(code, kind, params) and self._readable_body(code, kind)):
            return self._refusal(422, 'invalid', 'the notification is malformed')
        rule, args = request.env['ir.http']._match(stock_path)
        processed = Collector()
        request.update_context(**{PROCESSED: processed, INBOUND_EVENT_CONTEXT: INBOUND_EVENT_TOKEN})
        try:
            # In a savepoint: what the stock endpoint wrote before it refused must not be committed with the refusal.
            with request.env.cr.savepoint():
                # The gateway code and the kind of callback only; both come from the registry and ``KINDS``.
                _logger.info('Relaying %s callback from gateway %s.', kind, code)
                response = rule.endpoint(**args, **params)
        except HTTPException as error:
            # Stock refuses a bad signature with Forbidden; the gateway gets the same status as JSON, not an HTML page.
            return self._refusal(error.code, 'forbidden' if error.code == 403 else 'invalid', error.name)
        self._post_process(processed.items)
        if kind == 'return':
            # Stock redirects the browser to its own status page, which the guard closes; Nuxt
            # sends the payer to the LiwanOS status page instead.
            return request.make_response('', status=204)
        return response

    @staticmethod
    def _refusal(status, code, message):
        return request.make_json_response({'code': code, 'message': message}, status=status)

    @staticmethod
    def _readable_body(code, kind):
        """Whether the gateway's controller can read the body.

        A webhook listed in ``NOTIFICATION_SHAPES`` is read as JSON whatever its content type, so it must hold a
        whole notification. Of any other callback only a JSON body is checked, to be an object; a form or an empty
        body is left to the controller.
        """
        shape = NOTIFICATION_SHAPES.get((code, kind))
        sent_json = request.httprequest.method == 'POST' and request.httprequest.mimetype == 'application/json'
        if not (shape or sent_json):
            return True
        try:
            body = request.get_json_data()
        except (ValueError, RecursionError):
            return False
        return isinstance(body, dict) and (not shape or shape(body))

    @staticmethod
    def _post_process(transactions):
        """Post-process what this call processed now; the gateway waits only ``POST_PROCESS_LOCK_TIMEOUT_MS`` for a held row.

        The transactions keep the environment the stock controller elevated them in.
        """
        for tx in transactions:
            tx._liwan_post_process_now(POST_PROCESS_LOCK_TIMEOUT_MS)
