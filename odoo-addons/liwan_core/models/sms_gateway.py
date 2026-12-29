# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import hmac
import logging
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import requests

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.modules import module

_logger = logging.getLogger(__name__)

# The SMS provider is chosen by the operator, never by a tenant: ``liwan.login.sms.provider`` names it, and an
# empty value means Authentica when its credentials are present in the server environment, else no provider.
# ``simulator`` is the development and test implementation of the same interface and is refused in production.
PROVIDER_PARAM = 'liwan.login.sms.provider'
SIMULATOR = 'simulator'
AUTHENTICA = 'authentica'
# Authentica credentials are operator configuration in the server environment of the Odoo process: one account
# for every tenant on shared hosting, the customer's own account on customer-hosted deployments. They are never
# an ``ir.config_parameter`` (a tenant database row) and never leave this module.
AUTHENTICA_KEY_ENV = 'LIWAN_AUTHENTICA_API_KEY'
AUTHENTICA_TEMPLATE_ENV = 'LIWAN_AUTHENTICA_TEMPLATE_ID'
AUTHENTICA_ENDPOINT = 'https://api.authentica.sa/api/v2/send-otp'
AUTHENTICA_BALANCE_ENDPOINT = 'https://api.authentica.sa/api/v2/balance'
# Connect and read seconds. Each call is made once: a send retried after a read timeout could deliver two codes.
AUTHENTICA_TIMEOUT = (3, 5)
# Shorter: the balance read sits between two sends inside one sign-in request.
AUTHENTICA_BALANCE_TIMEOUT = (1, 2)
# An invalid recipient or input, and a rate limit: refusals that an empty balance never explains.
AUTHENTICA_FINAL_REFUSALS = (422, 429)
# Backup-only transport: complete dedicated credentials opt in, independently of the primary provider selection.
TWILIO_SERVICE_ENV = 'LIWAN_TWILIO_VERIFY_SERVICE_SID'
TWILIO_KEY_ENV = 'LIWAN_TWILIO_VERIFY_API_KEY_SID'
TWILIO_SECRET_ENV = 'LIWAN_TWILIO_VERIFY_API_KEY_SECRET'
TWILIO_ENDPOINT = 'https://verify.twilio.com/v2/Services/{service}/Verifications'
TWILIO_TIMEOUT = (3, 5)
SAUDI_MOBILE_PATTERN = re.compile(r'\+9665[0-9]{8}')
OTP_PATTERN = re.compile(r'[0-9]{6}')


_SIGNIN_ISSUER = object()
_SIGNIN_DELIVERY = ContextVar('liwan_signin_delivery', default=None)


@dataclass(frozen=True, repr=False)
class _SigninDeliveryScope:
    """Process-local authority for one validated, capped sign-in issuance; never an ORM context value."""
    issuer: object
    database: str
    record_id: int
    user_id: int
    channel: str
    destination: str
    code_hash: str


def _signin_delivery_valid(env, scope, channel, destination=None, body=None):
    if type(scope) is not _SigninDeliveryScope or scope.issuer is not _SIGNIN_ISSUER:
        return False
    if scope.database != env.cr.dbname or scope.channel != channel:
        return False
    if destination is not None and destination != scope.destination:
        return False
    if body is not None and (not isinstance(body, str) or not hmac.compare_digest(
            hashlib.sha256(body.encode()).hexdigest(), scope.code_hash)):
        return False
    record = env['liwan.login.code'].browse(scope.record_id).exists()
    if not record:
        return False
    record.invalidate_recordset()
    user = record.user_id
    user.invalidate_recordset()
    if (record.purpose != 'signin' or record.user_id.id != scope.user_id
            or record.channel != channel or record.destination != scope.destination
            or not hmac.compare_digest(record.code_hash, scope.code_hash)
            or record.revoked_at or record.consumed_at or record.expires_at <= fields.Datetime.now()
            or not user.active or user.share):
        return False
    current = user._liwan_account_address() if channel == 'email' else user.liwan_mobile
    return (current == scope.destination and (channel != 'sms' or bool(user.liwan_mobile_verified_at))
            and env['liwan.sms.gateway']._liwan_signin_user_allowed(user))


class SmsDeliveryError(Exception):
    """Provider acceptance could not be confirmed. It carries no detail: a provider answer can echo the number or the key."""


class SmsProviderUnavailable(SmsDeliveryError):
    """A transport outage: the configured backup gets one attempt."""


class SmsProviderRefused(SmsDeliveryError):
    """A refusal that does not state its cause: the configured backup gets one attempt only if the balance is empty."""


def _authentica_response(response, **_kwargs):
    """Reject known statuses before requests consumes even a redirect body."""
    if 200 <= response.status_code < 300:
        return response
    response.close()
    if response.status_code == 408 or 500 <= response.status_code < 600:
        _logger.warning('liwan sms authentica: delivery unavailable (HTTP %s)', response.status_code)
        raise SmsProviderUnavailable
    _logger.warning('liwan sms authentica: delivery refused (HTTP %s)', response.status_code)
    raise SmsDeliveryError if response.status_code in AUTHENTICA_FINAL_REFUSALS else SmsProviderRefused


def _authentica_balance_response(response, **_kwargs):
    """Reject anything but the documented status before requests consumes even a redirect body."""
    if response.status_code == 200:
        return response
    response.close()
    _logger.warning('liwan sms authentica: balance unavailable (HTTP %s)', response.status_code)
    raise SmsDeliveryError


def _json_object(response):
    """The JSON object of RESPONSE, or {} for any other body."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _authentica_balance_object(response):
    """Decode balance evidence without duplicate keys, nonfinite numbers or float rounding."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def finite_number(value):
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError from None
        if not number.is_finite():
            raise ValueError
        return number

    body = response.json(
        object_pairs_hook=unique_object,
        parse_int=finite_number, parse_float=finite_number, parse_constant=finite_number,
    )
    return body if isinstance(body, dict) else {}


class LiwanSmsGateway(models.AbstractModel):
    """The delivery of a sign-in code: one seam (``_liwan_send``), email through the tenant's mail server,
    and SMS through the configured primary with an optional backup for its outage or empty balance, or the
    simulator outside production.

    For SMS the message is the bare code: the provider's approved template supplies the wording. A provider
    that is a separate addon is added by naming it in ``_liwan_providers`` and handling it in ``_liwan_send``;
    ``super()`` keeps the other channels working.
    """
    _name = 'liwan.sms.gateway'
    _description = 'LiwanOS sign-in delivery gateway'
    _liwan_scope = 'global'

    @api.model
    def _liwan_provider(self):
        """The configured SMS provider, or ''.

        It is read through the cached ``_get_param`` accessor, as ``liwan.outbound.mail`` reads the sender,
        because the caller of a sign-in code is the pre-authenticated (or public) user of the login page.
        It returns a provider name, never a credential; ``_liwan_send`` decides what that name may do.
        """
        configured = (self.env['ir.config_parameter']._get_param(PROVIDER_PARAM) or '').strip().lower()
        if configured:
            return configured
        return AUTHENTICA if self._liwan_authentica_config() else ''

    @api.model
    def _liwan_providers(self):
        """The SMS providers this addon implements; an addon with a vendor adapter extends this."""
        return (SIMULATOR, AUTHENTICA)

    @api.model
    def _liwan_is_production(self):
        # A test run is never production, so no test needs a real provider (as the mobile gate does).
        return not module.current_test

    @api.model
    def _liwan_authentica_config(self):
        """``(api key, template id)`` from the server environment, or None until both are set and well formed."""
        key = os.environ.get(AUTHENTICA_KEY_ENV, '').strip()
        template = os.environ.get(AUTHENTICA_TEMPLATE_ENV, '').strip()
        return (key, int(template)) if key and template.isascii() and template.isdigit() else None

    @api.model
    def _liwan_twilio_config(self):
        """Dedicated Verify service and API key from the operator environment, or None."""
        service = os.environ.get(TWILIO_SERVICE_ENV, '').strip()
        key = os.environ.get(TWILIO_KEY_ENV, '').strip()
        secret = os.environ.get(TWILIO_SECRET_ENV, '')
        if (
            re.fullmatch(r'VA[0-9a-fA-F]{32}', service) and re.fullmatch(r'SK[0-9a-fA-F]{32}', key)
            and re.fullmatch(r'[!-~]+', secret) and not secret.upper().startswith('REPLACE_WITH')
        ):
            return service, key, secret
        return None

    @api.model
    def _liwan_sms_available(self):
        """Whether the SMS channel may be offered: a configured provider, or the simulator outside production."""
        provider = self._liwan_provider() or SIMULATOR
        if provider not in self._liwan_providers():
            return False
        if provider == AUTHENTICA:
            return self._liwan_authentica_config() is not None
        return not self._liwan_is_production()

    @api.model
    def _liwan_signin_user_allowed(self, user):
        """Owner extension point for rechecking a sign-in account at its delivery boundary."""
        return True

    @api.model
    def _liwan_code_delivery_allowed(self, purpose):
        """Owner extension point before code creation; callers still enforce all account and rate gates."""
        return True

    @api.model
    def _liwan_require_delivery(self, channel, destination, body):
        """Policy extension point before dispatch, including the simulator and email queue.

        The base adds no restriction; owning addons may refuse before a transport or queue is reached.
        """

    @api.model
    def _liwan_send(self, channel, destination, body):
        """Deliver the code BODY to DESTINATION over CHANNEL; refuse SMS when no provider is configured.

        BODY is the bare code: the email layout and the SMS template supply the wording. A provider that refuses
        or times out raises :class:`SmsDeliveryError`; the caller turns it into a channel the user can replace with email.
        """
        self._liwan_require_delivery(channel, destination, body)
        if channel == 'email':
            self.env['liwan.account.mail']._liwan_send_code(destination, body)
        elif channel == 'sms':
            if not self._liwan_sms_available():
                msg = 'channel_unavailable'
                raise ValidationError(msg)
            if (self._liwan_provider() or SIMULATOR) == AUTHENTICA:
                try:
                    self._liwan_send_authentica(destination, body)
                except SmsDeliveryError as failure:
                    if not self._liwan_backup_applies(failure):
                        raise
                    # A timeout may already have delivered the primary copy. Both copies carry our one local code.
                    self._liwan_send_twilio(destination, body)
            else:
                _logger.info('liwan sms simulator (%s characters): no provider configured', len(body))
        else:
            msg = 'invalid_channel'
            raise ValidationError(msg)

    @api.model
    def _liwan_backup_applies(self, failure):
        """Whether the backup is configured and FAILURE is an Authentica outage or a refusal for an empty balance."""
        if not self._liwan_twilio_config():
            return False
        if isinstance(failure, SmsProviderUnavailable):
            return True
        return isinstance(failure, SmsProviderRefused) and self._liwan_authentica_exhausted()

    @api.model
    def _liwan_authentica_exhausted(self):
        """Read the Authentica balance once: True only for a confirmed finite balance at or below zero.

        Authentica documents no status or body for a refusal caused by the balance, so the balance itself is the
        only evidence. A failed or malformed read proves nothing and leaves the refusal a refusal.
        """
        key, _template_id = self._liwan_authentica_config()
        response = None
        try:
            response = requests.get(
                AUTHENTICA_BALANCE_ENDPOINT,
                headers={'X-Authorization': key, 'Accept': 'application/json'},
                timeout=AUTHENTICA_BALANCE_TIMEOUT,
                allow_redirects=False,
                stream=True,
                hooks={'response': _authentica_balance_response},
            )
            body = _authentica_balance_object(response)
        except SmsDeliveryError:
            return False
        except (requests.RequestException, ValueError) as error:
            _logger.warning('liwan sms authentica: balance unavailable (%s)', type(error).__name__)
            return False
        finally:
            if response is not None:
                response.close()
        data = body.get('data')
        balance = data.get('balance') if isinstance(data, dict) else None
        is_number = isinstance(balance, Decimal) and balance.is_finite()
        if isinstance(balance, str) and re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?', balance):
            # The provider also returns decimal text; float conversion could round a tiny positive to zero.
            balance = Decimal(balance)
            is_number = True
        exhausted = body.get('success') is True and is_number and balance <= 0
        if exhausted:
            _logger.warning('liwan sms authentica: balance exhausted')
        return exhausted

    @api.model
    def _liwan_send_authentica(self, mobile, code):
        """Send OUR code through Authentica's template once.

        The ``otp`` field makes Authentica deliver the code Odoo generated and verifies locally, so there is one
        source of truth. The approved template must accept a caller-supplied OTP. Nothing the provider answers
        is logged: only the failure class and the HTTP status.
        """
        config = self._liwan_authentica_config()
        if not config:
            raise SmsDeliveryError
        key, template_id = config
        response = None
        try:
            response = requests.post(
                AUTHENTICA_ENDPOINT,
                json={'method': 'sms', 'phone': mobile, 'otp': code, 'template_id': template_id},
                headers={'X-Authorization': key, 'Accept': 'application/json'},
                timeout=AUTHENTICA_TIMEOUT,
                allow_redirects=False,
                stream=True,
                hooks={'response': _authentica_response},
            )
            acknowledged = _json_object(response).get('success') is True
        except requests.exceptions.SSLError:
            # Certificate/handshake validation failures must never be converted into an alternate delivery path.
            _logger.warning('liwan sms authentica: TLS validation failed')
            raise SmsDeliveryError from None
        except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError) as error:
            _logger.warning('liwan sms authentica: delivery failed (%s)', type(error).__name__)
            raise SmsProviderUnavailable from None
        except (requests.RequestException, ValueError) as error:
            _logger.warning('liwan sms authentica: delivery failed (%s)', type(error).__name__)
            raise SmsDeliveryError from None
        finally:
            if response is not None:
                response.close()
        if not acknowledged:
            _logger.warning('liwan sms authentica: delivery refused (HTTP %s)', response.status_code)
            raise SmsProviderRefused

    @api.model
    def _liwan_send_twilio(self, mobile, code):
        """Deliver our Saudi sign-in code once via Verify; local issuance and verification stay authoritative."""
        config = self._liwan_twilio_config()
        if not config or not isinstance(mobile, str) or not isinstance(code, str):
            raise SmsDeliveryError
        if not SAUDI_MOBILE_PATTERN.fullmatch(mobile) or not OTP_PATTERN.fullmatch(code):
            raise SmsDeliveryError
        service, key, secret = config
        try:
            response = requests.post(
                TWILIO_ENDPOINT.format(service=service),
                data={'To': mobile, 'Channel': 'sms', 'CustomCode': code, 'Locale': 'ar'},
                auth=(key, secret),
                headers={'Accept': 'application/json'},
                timeout=TWILIO_TIMEOUT,
                allow_redirects=False,
            )
            body = response.json() if 200 <= response.status_code < 300 else None
        except (requests.RequestException, ValueError) as error:
            _logger.warning('liwan sms twilio: delivery failed (%s)', type(error).__name__)
            raise SmsDeliveryError from None
        acknowledged = (
            isinstance(body, dict) and body.get('status') == 'pending'
            and isinstance(body.get('sid'), str) and re.fullmatch(r'VE[0-9a-fA-F]{32}', body['sid'])
            and body.get('service_sid') == service and body.get('to') == mobile and body.get('channel') == 'sms'
        )
        if not acknowledged:
            _logger.warning('liwan sms twilio: delivery refused (HTTP %s)', response.status_code)
            raise SmsDeliveryError
