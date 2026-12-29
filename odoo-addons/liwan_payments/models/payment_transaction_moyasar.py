# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import urls

from .payer_service import OPEN_CHECKOUT
from .payment_provider import _MOYASAR_WEBHOOK_CONTEXT, _MOYASAR_WEBHOOK_TOKEN
from .payment_provider_moyasar import is_text
from odoo.addons.liwan_payments.controllers.moyasar import FETCH_FAILURES, RETURN_PATH
from odoo.addons.payment import utils as payment_utils

_logger = logging.getLogger(__name__)

# The invoice metadata key that names the transaction; Moyasar returns an invoice's metadata as the server set it.
METADATA_REFERENCE = 'liwan_reference'
CAPTURED = ('paid', 'captured')
DECLINED = ('failed', 'expired')
REVERSED = ('refunded', 'voided')
# The payment statuses an off-session charge acts on; ``initiated`` is a payment waiting for the payer's 3-D Secure.
CHARGE_STATUSES = (*CAPTURED, 'authorized', *DECLINED, *REVERSED, 'initiated')
# The states of an earlier checkout whose hosted invoice may still take the payer's money.
PAYABLE_STATES = ('draft', 'pending', 'error')


def _is_payment(payment, invoice_id):
    """Whether ``payment`` has the fields settlement reads, of the right types, and belongs to ``invoice_id``."""
    return (
        isinstance(payment, dict)
        and is_text(payment.get('id'))
        and is_text(payment.get('status'))
        and type(payment.get('amount')) is int and payment['amount'] >= 0
        and is_text(payment.get('currency'))
        and payment.get('invoice_id') in (None, invoice_id)
    )


class PaymentTransaction(models.Model):
    """A Moyasar checkout is a hosted invoice; it settles only from the invoice Moyasar reports for it."""

    _inherit = 'payment.transaction'

    def _get_specific_rendering_values(self, processing_values):
        """Create the hosted invoice for exactly this transaction and redirect the payer to it."""
        if self.provider_code != 'moyasar':
            return super()._get_specific_rendering_values(processing_values)
        try:
            invoice = self._send_api_request('POST', '/invoices', json=self._liwan_moyasar_invoice_payload())
        except (ValidationError, ValueError):
            invoice = None
        if not (isinstance(invoice, dict) and is_text(invoice.get('id')) and is_text(invoice.get('url'))
                and invoice['url'].startswith('https://')):
            self._set_error(self.env._("Moyasar could not start the payment."))
            return {}
        self.provider_reference = invoice['id']
        # A GET form drops the action's own query, so its parameters travel as the form's fields.
        checkout = urlsplit(invoice['url'])
        return {
            'api_url': urlunsplit(checkout._replace(query='', fragment='')),
            'url_params': dict(parse_qsl(checkout.query)),
        }

    def _liwan_moyasar_invoice_payload(self):
        """The invoice of this transaction: its exact amount in halalas, its reference, its expiry and the return URL.

        The invoice expires when the payer service lets the document start another checkout (``OPEN_CHECKOUT``),
        so two hosted invoices of one document are never payable at once. The reference in the return URL only
        tells the return which checkout to fetch from Moyasar. No ``callback_url`` is sent: Moyasar POSTs the
        invoice there unauthenticated; the webhook, which carries the shared secret, notifies instead.
        """
        return_url = self._liwan_moyasar_return_url()
        expires = fields.Datetime.now() + OPEN_CHECKOUT
        return {
            'amount': payment_utils.to_minor_currency_units(self.amount, self.currency_id),
            'currency': self.currency_id.name,
            'description': self.reference,
            'success_url': return_url,
            'back_url': return_url,
            'expired_at': expires.strftime('%Y-%m-%dT%H:%M:%SZ'),
            'metadata': {METADATA_REFERENCE: self.reference},
        }

    def _liwan_moyasar_return_url(self):
        """Where Moyasar sends the payer back; the reference only tells the return which checkout to fetch."""
        return f"{urls.urljoin(self.get_base_url(), RETURN_PATH)}?{urlencode({'reference': self.reference})}"

    @api.model
    def _liwan_release_earlier_checkouts(self, transactions):
        """Cancel at Moyasar the hosted invoices among ``transactions`` that the payer could still pay.

        Only a checkout younger than ``OPEN_CHECKOUT`` has an invoice that has not expired. When Moyasar refuses the
        cancel, the invoice may have been paid meanwhile: it is fetched and settled first, and a paid one is
        recorded now. An earlier checkout otherwise stays as it is, so a capture that reached it anyway is still
        recorded (and becomes due back) by its webhook or the reconciliation.
        """
        paid = super()._liwan_release_earlier_checkouts(transactions)
        since = fields.Datetime.now() - OPEN_CHECKOUT
        payable = transactions.filtered(
            lambda tx: tx.provider_code == 'moyasar' and tx.operation == 'online_redirect'
            and not tx.source_transaction_id and tx.provider_reference and tx.state in PAYABLE_STATES
            and tx.create_date >= since,
        )
        for tx in payable:
            try:
                tx._send_api_request('PUT', f'/invoices/{quote(tx.provider_reference, safe="")}/cancel')
            except ValidationError as error:
                # Moyasar's refusal text is reduced to its HTTP status (``_parse_response_error``), the last line here.
                _logger.warning('Could not cancel the Moyasar invoice of transaction %s: %s',
                                tx.reference, str(error).splitlines()[-1])
                paid = tx._liwan_moyasar_settle_uncancelled() or paid
            except ValueError:
                _logger.warning('Could not read the Moyasar answer to cancelling transaction %s', tx.reference)
        return paid

    def _liwan_moyasar_settle_uncancelled(self):
        """Settle a checkout whose invoice Moyasar would not cancel; return whether it is paid."""
        self.ensure_one()
        try:
            self._liwan_moyasar_fetch_and_settle()
        except FETCH_FAILURES as error:
            _logger.warning('Moyasar gave no usable answer for transaction %s (%s)', self.reference, type(error).__name__)
            return False
        self._liwan_post_process_now()
        return self.state == 'done'

    def _extract_amount_data(self, payment_data):
        if self.provider_code != 'moyasar':
            return super()._extract_amount_data(payment_data)
        return {
            'amount': payment_utils.to_major_currency_units(payment_data['amount'], self.currency_id),
            'currency_code': payment_data['currency'],
        }

    def _apply_updates(self, payment_data):
        """Only a paid or captured payment confirms the money; a refunded or voided one never does."""
        if self.provider_code != 'moyasar':
            return super()._apply_updates(payment_data)
        status = payment_data['status']
        if status in CAPTURED:
            self._set_done()
        elif status == 'authorized':
            if self.provider_id.support_manual_capture:
                self._set_authorized()
            else:
                self._set_pending(
                    state_message=self.env._('Moyasar payment is authorized and awaiting capture.'),
                    extra_allowed_states=('error',),
                )
        elif status in DECLINED:
            self._set_error(self.env._('Moyasar declined the payment.'))
        elif status in REVERSED:
            self._set_error(self.env._('Moyasar payment is voided or refunded and cannot confirm capture.'))
        else:
            _logger.info('Moyasar payment of transaction %s is %s; nothing changes.', self.reference, status)
        return None

    def _liwan_gateway_inquiry(self, provider, identity):
        if identity.provider_code != 'moyasar':
            return super()._liwan_gateway_inquiry(provider, identity)
        return provider._send_api_request(
            'GET', f'/invoices/{quote(identity.provider_reference, safe="")}', reference=identity.reference,
        )

    def _liwan_settle_inquiry(self, data):
        """The reconciliation settles a captured payment only; a decline is left to the webhook."""
        if self.provider_code != 'moyasar':
            return super()._liwan_settle_inquiry(data)
        return self._liwan_moyasar_settle(data)

    def _liwan_moyasar_process_webhook(self, payment_id):
        """Verify an authenticated webhook's existing checkout, including after non-payment suspension or expiry.

        The controller checks the shared secret and account mode first. The untrusted browser return never calls
        this method. Its private scope permits only this provider's GET of this existing hosted invoice.
        """
        self.ensure_one()
        if (self.provider_code != 'moyasar' or self.operation != 'online_redirect'
                or self.source_transaction_id or not self.provider_reference):
            return 'invalid_response'
        endpoint = f'/invoices/{quote(self.provider_reference, safe="")}'
        scope = (_MOYASAR_WEBHOOK_TOKEN, self.provider_id.id, endpoint)
        return self.with_context(**{_MOYASAR_WEBHOOK_CONTEXT: scope})._liwan_moyasar_fetch_and_settle(payment_id)

    def _liwan_moyasar_fetch_and_settle(self, payment_id=None):
        """Fetch this checkout's invoice with the tenant's secret key and settle from it.

        :param str payment_id: the payment a callback names; its status is applied when no payment is captured.
        :return: a reason code when nothing is settled, else ``None``.
        :raise ValidationError: when Moyasar refuses the request or cannot be reached.
        """
        self.ensure_one()
        invoice = self._send_api_request('GET', f'/invoices/{quote(self.provider_reference, safe="")}')
        return self._liwan_moyasar_settle(invoice, payment_id)

    def _liwan_moyasar_settle(self, invoice, payment_id=None):
        """Process the deciding payment of ``invoice`` once the invoice proves it is this checkout's.

        The deciding payment is the invoice's paid or captured one; without one, the payment ``payment_id`` names,
        so a callback records a decline. Nothing is processed unless the invoice and that payment carry this
        checkout's invoice id, reference, exact amount in halalas and currency.

        :return: a reason code when nothing is processed, else ``None``.
        """
        self.ensure_one()
        reason = self._liwan_moyasar_invoice_rejection(invoice)
        if reason:
            return reason
        payments = invoice['payments']
        payment = next((item for item in payments if item['status'] in CAPTURED), None) or next(
            (item for item in payments if payment_id and item['id'] == payment_id), None,
        )
        if not payment:
            return 'not_captured'
        reason = self._liwan_moyasar_amount_rejection(payment)
        if reason:
            return reason
        self._process('moyasar', {
            'reference': self.reference,
            'invoice_id': invoice['id'],
            'payment_id': payment['id'],
            'status': payment['status'],
            'amount': payment['amount'],
            'currency': payment['currency'],
        })
        return None

    def _liwan_moyasar_invoice_rejection(self, invoice):
        if not isinstance(invoice, dict):
            return 'invalid_response'
        metadata, payments = invoice.get('metadata'), invoice.get('payments')
        if (
            not is_text(invoice.get('id'))
            or not isinstance(metadata, dict)
            or not isinstance(payments, list)
            or not all(_is_payment(payment, invoice['id']) for payment in payments)
        ):
            return 'invalid_response'
        if invoice['id'] != self.provider_reference or metadata.get(METADATA_REFERENCE) != self.reference:
            return 'order_mismatch'
        return self._liwan_moyasar_amount_rejection(invoice)

    def _liwan_moyasar_amount_rejection(self, record):
        """Whether an invoice or a payment carries another amount or currency than this transaction."""
        if type(record.get('amount')) is not int or not is_text(record.get('currency')):
            return 'invalid_response'
        if record['currency'] != self.currency_id.name:
            return 'currency_mismatch'
        if record['amount'] != payment_utils.to_minor_currency_units(self.amount, self.currency_id):
            return 'amount_mismatch'
        return None

    # === Off-session charge by a saved card (``liwan.payments.service._liwan_charge_invoice``) ===

    def _liwan_moyasar_charge_payload(self, token_ref, callback_url):
        """The charge request of this attempt: its exact amount in halalas, its reference and its idempotency key.

        3-D Secure is off: the payer is not there to complete it, and an active token is not asked for it by default.
        """
        self.ensure_one()
        return {
            'given_id': self.liwan_given_id,
            'amount': payment_utils.to_minor_currency_units(self.amount, self.currency_id),
            'currency': self.currency_id.name,
            'description': self.reference,
            'callback_url': callback_url,
            'metadata': {METADATA_REFERENCE: self.reference},
            'source': {'type': 'token', 'token': token_ref, '3ds': False},
        }

    def _liwan_moyasar_charge_rejection(self, payment):
        """A reason code when ``payment`` is not this attempt's payment: other id, reference, amount or currency."""
        if not (
            isinstance(payment, dict) and is_text(payment.get('id')) and is_text(payment.get('status'))
            and isinstance(payment.get('metadata'), dict)
        ):
            return 'invalid_response'
        if (
            payment['id'] != self.liwan_given_id
            or payment['metadata'].get(METADATA_REFERENCE) != self.reference
            or payment.get('invoice_id') is not None
        ):
            return 'order_mismatch'
        return self._liwan_moyasar_amount_rejection(payment)

    @staticmethod
    def _liwan_moyasar_decline_code(payment):
        """The numeric response code of a declined payment (the issuer's reason), or ``None``."""
        source = payment.get('source')
        code = source.get('response_code') if isinstance(source, dict) else None
        if isinstance(code, int) and not isinstance(code, bool):
            code = str(code)
        return code if isinstance(code, str) and code.isdigit() else None

    @staticmethod
    def _liwan_moyasar_demands_authentication(payment):
        """Whether ``payment`` carries the page of a 3-D Secure demand (the page address itself is never read further)."""
        source = payment.get('source')
        return isinstance(source, dict) and is_text(source.get('transaction_url'))

    def _liwan_moyasar_settle_charge(self, payment, ended_reason=None):
        """Apply Moyasar's answer to this off-session charge, once it proves to be this attempt's payment.

        A paid payment confirms the money and a failed one ends the attempt as ``declined``. A payment that is still
        ``initiated`` is not final and nobody completes a 3-D Secure here: it changes nothing but a hint
        (``authentication_required``) when its answer carries the page of a 3-D Secure demand, which the caller then
        voids; the page address is never kept. ``ended_reason`` is that caller's, after the void (an attempt that carries the
        hint has it too, whoever asks): a payment that is failed, voided, refunded or expired ends the attempt with it.
        An attempt already ended (for 3-D Secure, or by a key change) is still recorded when a capture arrives (``paid_after_ended``: the money is due back); any other answer leaves it as it
        is. An answer that is not this attempt's payment, or a status it does not know, changes nothing.

        :return: whether the answer was this attempt's payment, in a status it acts on.
        """
        self.ensure_one()
        reason = self._liwan_moyasar_charge_rejection(payment)
        if reason:
            _logger.warning('The Moyasar answer to the charge of transaction %s was not used: %s', self.reference, reason)
            return False
        status = payment['status']
        if status not in CHARGE_STATUSES:
            _logger.info('Moyasar payment of transaction %s is %s; nothing changes.', self.reference, status)
            return False
        ended = self.state == 'error'
        if not ended_reason and self.state == 'draft' and self.liwan_charge_reason == 'authentication_required':
            ended_reason = 'authentication_required'  # A void the gateway confirms only now (the cron) ends it the same way.
        if status == 'initiated':
            # Written only when it changes: a rewrite of the same value still moves ``write_date``, and a caller on an
            # older snapshot (the key change) could no longer lock the row.
            if (
                not ended and self._liwan_moyasar_demands_authentication(payment)
                and self.liwan_charge_reason != 'authentication_required'
            ):
                self.liwan_charge_reason = 'authentication_required'
            return True
        if ended and status not in (*CAPTURED, 'authorized'):
            return True
        if ended_reason and status in (*DECLINED, *REVERSED):
            self.liwan_gateway_checked_at = fields.Datetime.now()  # The cron asks again an hour from now, not at once.
            self._liwan_charge_fail(ended_reason, self.env._("The card asked for authentication, which a saved card cannot give."))
            return True
        self.provider_reference = payment['id']
        self._process('moyasar', {
            'reference': self.reference,
            'payment_id': payment['id'],
            'status': status,
            'amount': payment['amount'],
            'currency': payment['currency'],
        })
        if ended:
            if self.state != 'error':
                self.liwan_charge_reason = 'paid_after_ended'
        elif self.state == 'error':
            self.liwan_charge_reason = 'declined' if status in DECLINED else 'gateway_refused'
        elif self.state != 'draft':
            self.liwan_charge_reason = False
        return True
