# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import timedelta

from werkzeug.exceptions import Forbidden, ServiceUnavailable

from odoo import fields, http
from odoo.exceptions import ValidationError
from odoo.http import request

_logger = logging.getLogger(__name__)

# What a failed request to Moyasar raises: a refusal or an unreachable gateway (ValidationError), or a body
# that is not JSON (ValueError).
FETCH_FAILURES = (ValidationError, ValueError)
# The reasons a verified callback settled nothing that an operator should see; the rest are a payment in progress.
REPORTED_REASONS = {'invalid_response', 'order_mismatch', 'amount_mismatch', 'currency_mismatch'}
# A Moyasar hosted checkout; a refund recorded on it is a child transaction and is never settled by a callback.
CHECKOUT = (('provider_code', '=', 'moyasar'), ('operation', '=', 'online_redirect'), ('source_transaction_id', '=', False))
# The states in which a payer's return may still change a checkout; a settled or cancelled one is never fetched.
UNSETTLED = ('draft', 'pending', 'authorized', 'error')
# The return is unauthenticated: one checkout is fetched from Moyasar at most once in this interval.
RETURN_FETCH_INTERVAL = timedelta(seconds=30)
# The two routes, reached only through the relay; the provider registry and the invoice payload name them too.
WEBHOOK_PATH = '/payment/moyasar/webhook'
RETURN_PATH = '/payment/moyasar/return'


def _transactions():
    """The transaction model elevated: a gateway callback has no user, and the model and the keys are system-only."""
    return request.env['payment.transaction'].sudo()


def _report(tx, reason):
    if reason in REPORTED_REASONS:
        # The reference and the reason code only: the answer itself can carry the payer's card and details.
        _logger.warning('A Moyasar callback for transaction %s settled nothing: %s', tx.reference, reason)


class MoyasarController(http.Controller):
    """Moyasar's webhook and the payer's return, reached only through the LiwanOS relay (``hooks.py``).

    Neither trusts what it receives. Moyasar signs nothing: the webhook carries the shared secret the tenant set on
    it, which is checked first, and the return is an unsigned redirect. Both then fetch the invoice from Moyasar
    with the tenant's own secret key and settle only from that answer (``payment_transaction_moyasar.py``).
    """

    @http.route(WEBHOOK_PATH, type='http', auth='public', methods=['POST'], csrf=False, save_session=False)
    def moyasar_webhook(self, **_query):
        """Settle the checkout the notification names, from the invoice as Moyasar reports it.

        The relay has checked the body's shape (``_is_moyasar_notification``). A notification of a payment that no
        LiwanOS checkout started (no invoice, or another one) is acknowledged and changes nothing.

        :return: An empty string to acknowledge the notification.
        :raise Forbidden: when the shared secret or the account mode does not match.
        :raise ServiceUnavailable: when Moyasar cannot be asked now; it sends the notification again.
        """
        notification = request.get_json_data()
        payment = notification['data']
        invoice_id = payment.get('invoice_id')
        tx = invoice_id and _transactions().search([
            *CHECKOUT, ('provider_reference', '=', invoice_id),
        ], limit=1)
        if not tx:
            return ''
        provider = tx.provider_id
        if not provider._liwan_moyasar_webhook_secret_matches(notification.get('secret_token')):
            _logger.warning('Refused a Moyasar notification for transaction %s: wrong secret.', tx.reference)
            raise Forbidden()
        if notification['live'] != provider._liwan_moyasar_is_live():
            _logger.warning('Refused a Moyasar notification for transaction %s: other account mode.', tx.reference)
            raise Forbidden()
        try:
            reason = tx._liwan_moyasar_fetch_and_settle(payment['id'])
        except FETCH_FAILURES as error:
            _logger.info('Moyasar gave no usable answer for transaction %s (%s)', tx.reference, type(error).__name__)
            raise ServiceUnavailable() from error
        _report(tx, reason)
        return ''

    @http.route(RETURN_PATH, type='http', auth='public', methods=['GET'], csrf=False, save_session=False)
    def moyasar_return_from_checkout(self, **query):
        """Settle the payer's checkout from the invoice as Moyasar reports it; the query only names what to fetch.

        ``reference`` is the transaction reference LiwanOS put in the return URL and ``id`` the payment Moyasar
        appends; the status Moyasar appends is never read. Anyone can call this, so Moyasar is asked only for an
        unsettled checkout, only when a payment is named, and at most once per ``RETURN_FETCH_INTERVAL``. Otherwise,
        and when the gateway cannot be asked now, the webhook or the reconciliation settles the checkout.
        """
        reference, payment_id = query.get('reference'), query.get('id')
        if not (isinstance(reference, str) and reference and isinstance(payment_id, str) and payment_id):
            return ''
        now = fields.Datetime.now()
        tx = _transactions().search([
            *CHECKOUT, ('reference', '=', reference), ('provider_reference', '!=', False), ('state', 'in', UNSETTLED),
        ], limit=1)
        if not tx or (tx.liwan_gateway_checked_at and tx.liwan_gateway_checked_at > now - RETURN_FETCH_INTERVAL):
            return ''
        tx.liwan_gateway_checked_at = now
        try:
            reason = tx._liwan_moyasar_fetch_and_settle(payment_id)
        except FETCH_FAILURES as error:
            _logger.info('Moyasar gave no usable answer for transaction %s (%s)', tx.reference, type(error).__name__)
            return ''
        _report(tx, reason)
        return ''
