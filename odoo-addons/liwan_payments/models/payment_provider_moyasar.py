# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hmac
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import urls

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
# The cheapest authenticated read: it proves the secret key without creating anything.
MOYASAR_KEY_CHECK = '/invoices'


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
        return (self.moyasar_secret_key, '')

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
        return None

    def action_check_moyasar_keys(self):
        """Check the secret key against the provider's mode and the gateway; answer as a stock provider action.

        :raise ValidationError: when the key is for the other mode or the gateway refuses it.
        """
        self.ensure_one()
        if not (self.moyasar_secret_key or '').startswith(MOYASAR_KEY_PREFIX.get(self.state, '')):
            raise ValidationError(self.env._("The Moyasar secret key is not for this mode."))
        self._send_api_request('GET', MOYASAR_KEY_CHECK)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'type': 'success', 'message': self.env._("Moyasar accepted the keys.")},
        }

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
