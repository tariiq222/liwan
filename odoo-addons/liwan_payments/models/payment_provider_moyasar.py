# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import hmac
import logging
import re
from urllib.parse import quote

import requests

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import urls

from .payment_transaction import Collector
from odoo.addons.liwan_payments.const import (
    CANDIDATE_KEY,
    COMMITTED_KEY,
    REPLACEMENT_KEY,
)

_payment_provider_logger = logging.getLogger('odoo.addons.payment.models.payment_provider')

MOYASAR_API = 'https://api.moyasar.com/v1/'
# The gateway's edge refuses some default client agents; a generic, product-neutral one is sent instead.
MOYASAR_USER_AGENT = 'payments-client/1.0'
# A Moyasar merchant account settles in Saudi riyals only.
MOYASAR_CURRENCY = 'SAR'
# The stock payment methods the hosted invoice page takes: cards (with their Visa and Mastercard brands) and mada.
MOYASAR_PAYMENT_METHOD_CODES = {'card', 'visa', 'mastercard', 'mada'}
# A secret key names its mode; a test key must never run a live gateway, nor a live key a test one.
MOYASAR_KEY_PREFIX = {'test': 'sk_test_', 'enabled': 'sk_live_'}
# The publishable key is the public half of the account, used by the payer's browser to save a card; it names its mode too.
MOYASAR_PUBLISHABLE_PREFIX = {'test': 'pk_test_', 'enabled': 'pk_live_'}
# The cheapest authenticated read: it proves the secret key without creating anything.
MOYASAR_KEY_CHECK = '/invoices'
# The context key under which a request collects the HTTP status of the answers it gets (see ``_liwan_moyasar_call``).
HTTP_STATUS = 'liwan_moyasar_http_status'
# The HTTP statuses of a refused key.
KEY_REFUSED = (401, 403)
LAST_FOUR = re.compile(r'\d{4}')


def is_text(value):
    return isinstance(value, str) and bool(value)


class MoyasarError(ValidationError):
    """A request to Moyasar that failed: ``status`` is the HTTP status of its refusal, ``None`` when no answer came.

    ``replaced`` says the answer came to the replacement key (``REPLACEMENT_KEY``): the account behind that key may be
    another one, so a 404 then proves nothing about the stored one.

    The message carries nothing of the gateway's answer, which can repeat the payer's card and details.
    """

    def __init__(self, status, replaced=False):
        super().__init__("The Moyasar request failed.")
        self.status = status
        self.replaced = replaced


class PaymentProvider(models.Model):
    """Moyasar as a stock payment provider: the tenant connects its own merchant account.

    Odoo has no Moyasar module, so the provider is built the way a stock provider module is: a code added to the
    selection, its own key fields, the stock request hooks and a redirect form (the hosted invoice page). The keys
    are encrypted at rest like the Paymob ones (``payment_provider.py``), system-only and never logged.
    """

    _inherit = 'payment.provider'

    code = fields.Selection(selection_add=[('moyasar', 'Moyasar')], ondelete={'moyasar': 'set default'})
    liwan_moyasar_secret_key_enc = fields.Char(groups='base.group_system', copy=False)
    liwan_moyasar_webhook_secret_enc = fields.Char(groups='base.group_system', copy=False)
    moyasar_secret_key = fields.Char(
        string="Moyasar Secret Key", compute='_compute_moyasar_secret_key', inverse='_inverse_moyasar_secret_key',
        store=False, groups='base.group_system',
    )
    moyasar_webhook_secret = fields.Char(
        string="Moyasar Webhook Secret", compute='_compute_moyasar_webhook_secret',
        inverse='_inverse_moyasar_webhook_secret', store=False, groups='base.group_system',
    )
    # A public key by Moyasar's design (the payer's browser sends the card with it), so it is stored as is and is not
    # a secret; it is the one credential a tenant may leave empty: without it the gateway takes hosted checkouts only.
    moyasar_publishable_key = fields.Char(string="Moyasar Publishable Key", copy=False)

    @api.depends('liwan_moyasar_secret_key_enc')
    def _compute_moyasar_secret_key(self):
        self._liwan_decrypt_key('moyasar_secret_key')

    @api.depends('liwan_moyasar_webhook_secret_enc')
    def _compute_moyasar_webhook_secret(self):
        self._liwan_decrypt_key('moyasar_webhook_secret')

    def _inverse_moyasar_secret_key(self):
        self._liwan_encrypt_key('moyasar_secret_key')

    def _inverse_moyasar_webhook_secret(self):
        self._liwan_encrypt_key('moyasar_webhook_secret')

    def _get_supported_currencies(self):
        supported_currencies = super()._get_supported_currencies()
        if self.code == 'moyasar':
            supported_currencies = supported_currencies.filtered(lambda currency: currency.name == MOYASAR_CURRENCY)
        return supported_currencies

    def _get_default_payment_method_codes(self):
        self.ensure_one()
        if self.code != 'moyasar':
            return super()._get_default_payment_method_codes()
        return MOYASAR_PAYMENT_METHOD_CODES

    def _build_request_url(self, endpoint, **kwargs):
        if self.code != 'moyasar':
            return super()._build_request_url(endpoint, **kwargs)
        return urls.urljoin(MOYASAR_API, endpoint.strip('/'))

    def _build_request_headers(self, method, endpoint, payload, **kwargs):
        if self.code != 'moyasar':
            return super()._build_request_headers(method, endpoint, payload, **kwargs)
        return {'Accept': 'application/json', 'User-Agent': MOYASAR_USER_AGENT}

    def _build_request_auth(self, **kwargs):
        """HTTP Basic with the secret key as the user and an empty password, as Moyasar authenticates."""
        if self.code != 'moyasar':
            return super()._build_request_auth(**kwargs)
        context = self.env.context
        return (context.get(CANDIDATE_KEY) or context.get(COMMITTED_KEY) or self.moyasar_secret_key, '')

    def _parse_response_error(self, response):
        """Report a Moyasar refusal by its status only: its body can repeat the payer's card and details."""
        if self.code != 'moyasar':
            return super()._parse_response_error(response)
        return str(response.status_code)

    def _log_request(self, method, url, payload, *, reference=None):
        """Log the provider only: a Moyasar payload names the document and the payer's return address."""
        if self.code != 'moyasar':
            return super()._log_request(method, url, payload, reference=reference)
        _payment_provider_logger.info('Sending a Moyasar API request for provider %s.', self.id)
        return None

    def _log_response(self, response, *, reference=None):
        """Log the provider id and the numeric HTTP status only: an invoice answer carries its payments' card data."""
        if self.code != 'moyasar':
            return super()._log_response(response, reference=reference)
        _payment_provider_logger.info('Moyasar API returned HTTP %s for provider %s.', response.status_code, self.id)
        statuses = self.env.context.get(HTTP_STATUS)
        if statuses is not None:
            statuses.items.append(response.status_code)
        return None

    def _parse_response_content(self, response, **kwargs):
        """An answer with no body (a deleted token answers 204) is an empty object."""
        if self.code != 'moyasar':
            return super()._parse_response_content(response, **kwargs)
        return response.json() if response.text else {}

    def _liwan_moyasar_check_modes(self, values, state):
        """Check, with no request, that the keys that will be in force suit the mode ``state``.

        ``values`` are the credentials a request is about to write; any other key is the stored one.

        :raise ValidationError: when the secret or the publishable key is for the other mode.
        """
        self.ensure_one()
        secret = values.get('moyasar_secret_key', self.moyasar_secret_key)
        if not (secret or '').startswith(MOYASAR_KEY_PREFIX.get(state, '')):
            raise ValidationError(self.env._("The Moyasar secret key is not for this mode."))
        publishable = values.get('moyasar_publishable_key', self.moyasar_publishable_key)
        if publishable and not publishable.startswith(MOYASAR_PUBLISHABLE_PREFIX.get(state, '')):
            raise ValidationError(self.env._("The Moyasar publishable key is not for this mode."))

    def action_check_moyasar_keys(self):
        """Check the secret key against the provider's mode and the gateway; answer as a stock provider action.

        :raise ValidationError: when the key is for the other mode or the gateway refuses it.
        """
        self.ensure_one()
        self._liwan_moyasar_check_modes({}, self.state)
        self._send_api_request('GET', MOYASAR_KEY_CHECK)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'type': 'success', 'message': self.env._("Moyasar accepted the keys.")},
        }

    def _liwan_moyasar_check_key(self, secret_key):
        """Ask the gateway whether ``secret_key`` is accepted, without storing it.

        :raise MoyasarError: when the gateway refuses the key or cannot be reached.
        """
        self.ensure_one()
        self.with_context(**{CANDIDATE_KEY: secret_key})._liwan_moyasar_call('GET', MOYASAR_KEY_CHECK)

    def _liwan_moyasar_key_fingerprint(self):
        """A digest of the secret key in force, so a token fetched with it can be told from one fetched with another key."""
        self.ensure_one()
        return self._liwan_moyasar_fingerprint_of(self.moyasar_secret_key)

    @staticmethod
    def _liwan_moyasar_fingerprint_of(secret_key):
        return hashlib.sha256((secret_key or '').encode()).hexdigest()

    def _liwan_moyasar_is_live(self):
        """Whether the stored secret key is a live one: the webhook takes the events of the key's own account mode.

        It does not follow the provider's state, so a payment already on its way is still recorded after the tenant
        switches the gateway off. Replacing the key with one of the other mode strands that mode's open checkouts.
        """
        self.ensure_one()
        return (self.moyasar_secret_key or '').startswith(MOYASAR_KEY_PREFIX['enabled'])

    def _liwan_moyasar_webhook_secret_matches(self, token):
        """Whether ``token`` is the webhook secret the tenant set on its Moyasar webhook, compared in constant time.

        Both sides are compared as UTF-8 bytes, so a non-ASCII token is a plain mismatch, never an error.
        """
        self.ensure_one()
        expected = self.moyasar_webhook_secret
        return bool(expected) and isinstance(token, str) and hmac.compare_digest(token.encode(), expected.encode())

    # === Saved cards and off-session charges (the gateway side of ``payment.token`` and ``liwan.payments.service``) ===

    def _liwan_moyasar_call(self, method, endpoint, **kwargs):
        """Send one request and tell a refusal from silence, without reading the gateway's text.

        Stock reduces every failure to a ``ValidationError``; the HTTP status of an answer is collected by
        ``_log_response`` so a caller can tell a refusal (``status`` is the HTTP status) from no answer at all
        (``status`` is ``None``: the gateway was not reached, or did not answer in time). A request refused for its key
        (401 or 403) is sent once more with the replacement key when the context holds one; an error of that second
        answer carries ``replaced``.

        :raise MoyasarError: when the gateway refuses the request or does not answer, whatever the transport failure;
            a successful answer that is not JSON (stock's ``requests`` error) is no usable answer either.
        """
        self.ensure_one()
        statuses = Collector()
        try:
            return self.with_context(**{HTTP_STATUS: statuses})._send_api_request(method, endpoint, **kwargs)
        except ValidationError as error:
            status = statuses.items[-1] if statuses.items else None
            replacement = self.env.context.get(REPLACEMENT_KEY)
            if replacement and status in KEY_REFUSED and CANDIDATE_KEY not in self.env.context:
                try:
                    return self.with_context(**{CANDIDATE_KEY: replacement})._liwan_moyasar_call(method, endpoint, **kwargs)
                except MoyasarError as replaced:
                    raise MoyasarError(replaced.status, replaced=True) from replaced
            raise MoyasarError(status) from error
        except requests.RequestException as error:
            # A transport failure stock does not reduce (an unreadable body, a bad redirect): no usable answer.
            raise MoyasarError(None) from error

    def _liwan_moyasar_fetch_token(self, token_id):
        """The token ``token_id`` as Moyasar holds it, with the secret key of this provider.

        Only what the saving of a card reads is returned: ``id``, ``status``, ``brand``, ``last_four`` (never the
        card's name or expiry), the ``metadata`` the browser sent when it created the token, and ``key_fingerprint``,
        the digest of the secret key that fetched it (``_liwan_moyasar_key_fingerprint``).

        :raise MoyasarError: when Moyasar refuses the request or cannot be reached.
        :raise ValueError: when the answer is not a token of the shape Moyasar documents, or is another token.
        """
        self.ensure_one()
        if not is_text(token_id):
            message = 'the token id is empty'
            raise ValueError(message)
        token = self._liwan_moyasar_call('GET', f'/tokens/{quote(token_id, safe="")}')
        if not (
            isinstance(token, dict) and token.get('id') == token_id and is_text(token.get('status'))
            and is_text(token.get('brand')) and isinstance(token.get('last_four'), str)
            and LAST_FOUR.fullmatch(token['last_four']) and isinstance(token.get('metadata'), dict)
        ):
            message = 'the answer is not a token'
            raise ValueError(message)
        return {
            **{key: token[key] for key in ('id', 'status', 'brand', 'last_four', 'metadata')},
            'key_fingerprint': self._liwan_moyasar_key_fingerprint(),
        }

    def _liwan_moyasar_delete_token(self, token_id):
        """Delete the token at Moyasar so it can no longer be charged; a token the stored key's account does not know counts as deleted.

        Only a definite answer counts: 204, or "not found" from the account behind the stored key. A "not found" to the
        replacement key is no answer about the stored account's token (the replacement may belong to another account).

        :raise MoyasarError: when Moyasar refuses the deletion (any refusal but that "not found") or cannot be reached.
        """
        self.ensure_one()
        try:
            self._liwan_moyasar_call('DELETE', f'/tokens/{quote(token_id, safe="")}')
        except MoyasarError as error:
            if error.status != 404 or error.replaced:
                raise

    def _liwan_moyasar_create_payment(self, payload, reference):
        """Send one charge request (``POST /payments``); ``payload['given_id']`` makes a retry return the first answer.

        :raise MoyasarError: when Moyasar refuses the request or does not answer; the outcome is then unknown
            unless ``status`` is a 4xx (a body that is not JSON has no status: the payment may exist).
        """
        self.ensure_one()
        return self._liwan_moyasar_call('POST', '/payments', json=payload, reference=reference)

    def _liwan_moyasar_void_payment(self, given_id):
        """Ask Moyasar to void the payment held under ``given_id`` (``POST /payments/{id}/void``).

        The answer is not trusted: the caller asks the gateway what the payment became (``_liwan_moyasar_fetch_payment``).

        :raise MoyasarError: when Moyasar refuses the request or does not answer.
        """
        self.ensure_one()
        self._liwan_moyasar_call('POST', f'/payments/{quote(given_id, safe="")}/void')

    def _liwan_moyasar_fetch_payment(self, given_id):
        """The payment Moyasar holds under ``given_id``.

        :raise MoyasarError: with ``status`` 404 when no such payment is known; ``None`` when no usable answer came.
        """
        self.ensure_one()
        return self._liwan_moyasar_call('GET', f'/payments/{quote(given_id, safe="")}')
