# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import http
from odoo.exceptions import MissingError, ValidationError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_payments.models.access_service import PROVIDERS_MANAGE
from odoo.addons.liwan_payments.models.payment_provider import ChargesUnresolved
from odoo.addons.liwan_payments.models.payment_provider_moyasar import MoyasarError
from odoo.addons.liwan_payments.models.payment_token import CardRemovalFailed
from odoo.addons.liwan_payments.serializers.provider import dump_provider

_logger = logging.getLogger(__name__)

FEATURE = 'payments.enabled'
STATES = ('disabled', 'test', 'enabled')
UPDATE_FIELDS = {'state', 'credentials', 'account_country', 'remove_cards'}
MAX_CREDENTIAL_LENGTH = 512
# What the stock sync raises when the gateway is unreachable, refuses the keys (ValidationError)
# or answers a body it cannot read (ValueError for bad JSON, KeyError for a missing key).
SYNC_FAILURES = (ValidationError, ValueError, KeyError)


def _offered_providers():
    """The current company's providers whose code LiwanOS offers, in registry order."""
    codes = list(request.env['liwan.payments.provider.registry']._liwan_provider_map())
    providers = request.env['payment.provider'].search([
        ('company_id', '=', request.env.company.id), ('code', 'in', codes),
    ])
    return providers.sorted(lambda provider: codes.index(provider.code))


def _offered_provider(provider_id):
    """One offered provider of the current company; anything else is the same 404."""
    provider = get_record('payment.provider', provider_id)
    if provider.company_id != request.env.company or not provider._liwan_payments_definition():
        raise MissingError(request.env._("Record does not exist"))
    return provider


def _parse_credentials(provider, credentials):
    if not isinstance(credentials, dict) or not credentials:
        raise ApiError(422, 'invalid', "credentials must be a non-empty object", field='credentials')
    allowed = provider._liwan_payments_definition()['credential_fields']
    values = {}
    for field, value in credentials.items():
        if field not in allowed:
            raise ApiError(422, 'unknown_field', f"credential {field!r} is not accepted", field=f'credentials.{field}')
        text = value.strip() if isinstance(value, str) else ''
        if not text or len(text) > MAX_CREDENTIAL_LENGTH:
            raise ApiError(422, 'invalid', "a credential is a non-empty text", field=f'credentials.{field}')
        values[field] = text
    return values


def _parse_account_country(provider, code):
    definition = provider._liwan_payments_definition().get('account_country')
    if not definition:
        raise ApiError(422, 'unknown_field', "this gateway has no account country", field='account_country')
    if code not in definition['codes']:
        raise ApiError(
            422, 'invalid', f"account_country must be one of {', '.join(definition['codes'])}", field='account_country',
        )
    return code


def _parse_state(state):
    if state not in STATES:
        raise ApiError(422, 'invalid', f"state must be one of {', '.join(STATES)}", field='state')
    return state


def _parse_remove_cards(value):
    if not isinstance(value, bool):
        raise ApiError(422, 'invalid', "remove_cards must be true or false", field='remove_cards')
    return value


def _require_configured(provider, entered=()):
    """Refuse to switch a gateway on while a credential it needs is missing, counting what the request enters."""
    missing = [field for field in provider._liwan_payments_missing_credentials() if field not in entered]
    if missing:
        raise ApiError(
            422, 'provider_not_configured', "enter every credential first", field=f'credentials.{missing[0]}',
        )


def _cards_not_removed():
    return ApiError(
        422, 'cards_not_removed', "the gateway could not remove a saved card; the mode and the keys are unchanged",
        field='state',
    )


def _hold_provider(provider):
    """Take the gateway's exclusive lock for the whole request: no card is saved or charged while its keys or mode change."""
    if not provider._liwan_payments_hold_exclusive():
        raise ApiError(
            409, 'provider_busy', "a card is being saved or charged with this gateway; repeat the request",
        )


def _charges_unresolved():
    return ApiError(
        422, 'charges_unresolved', "a charge of this gateway still waits for its answer; replace the key later",
        field='credentials',
    )


def _release_cards(provider, values, state, remove):
    """Free the gateway's saved cards before a change strands them; refuse, or ask to repeat, while any remain.

    :return: the open charges the new secret key ends, for ``_set_credentials``.
    """
    try:
        count, remaining, endable = provider._liwan_payments_release_cards(values, state, remove)
    except ChargesUnresolved as error:
        raise _charges_unresolved() from error
    except MoyasarError as error:
        # Raised before any card is removed: the gateway did not accept the new secret key.
        _logger.warning("Payment provider %s (id %s) refused the new secret key (HTTP %s).", provider.code, provider.id, error.status)
        raise ApiError(
            422, 'provider_sync_failed', "the gateway did not accept the new secret key; no saved card was removed",
            field='credentials',
        ) from error
    except CardRemovalFailed as error:
        raise _cards_not_removed() from error
    if count and not remove:
        raise ApiError(
            422, 'cards_exist', "the gateway holds saved cards; send remove_cards to remove them first",
            field='remove_cards', details={'count': count},
        )
    if remaining:
        raise ApiError(
            422, 'cards_remaining', "more saved cards remain; repeat the request", field='remove_cards',
            details={'count': remaining},
        )
    return endable


def _set_credentials(provider, values, endable):
    """Store the keys; the charges the new secret key ends are ended in the same transaction."""
    try:
        provider._liwan_payments_set_credentials(values, endable)
    except ChargesUnresolved as error:
        raise _charges_unresolved() from error


def _sync(provider):
    """Run the gateway check; any failure is a stable code, never the gateway's own text."""
    try:
        return provider._liwan_payments_sync()
    except SYNC_FAILURES as error:
        # The gateway's text can quote request details: the log keeps only the provider and the error class.
        _logger.warning(
            "Payment provider %s (id %s) sync failed: %s", provider.code, provider.id, type(error).__name__,
        )
        raise ApiError(422, 'provider_sync_failed', "the gateway could not confirm the account") from error


def _require_synced(provider):
    if _sync(provider) == 'methods_missing':
        raise ApiError(422, 'methods_missing', "the gateway account lacks a payment method this gateway needs")


class PaymentProviderController(http.Controller):

    @http.route('/api/v1/payments/providers', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(PROVIDERS_MANAGE)
    def list_providers(self, **_):
        items = [dump_provider(provider) for provider in _offered_providers()]
        return {'items': items, 'total': len(items)}

    @http.route('/api/v1/payments/providers/<int:provider_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(PROVIDERS_MANAGE)
    def update_provider(self, provider_id, **payload):
        """Enter keys, choose the account country or switch the mode.

        Whenever the gateway is on after the update, the gateway check runs in the same request,
        because the account is prepared for one mode with one set of keys; if the check fails,
        nothing of the update is kept.

        A change that would strand the gateway's saved cards (changing its mode, or replacing the Moyasar secret
        key) is refused with 422 ``cards_exist`` unless the body says ``remove_cards: true``. Then, once everything
        that can refuse has passed (the request's fields, the keys against the mode, the new secret key at the gateway
        itself), the cards are removed with the keys still in force, at most 50 a request, each removal committed at
        once (a later failure never restores a card the gateway already deleted); 422 ``cards_remaining`` asks the
        tenant to repeat the request. Only when none remain are the new keys and mode applied, and a failure of the
        gateway check then keeps nothing of them. A new secret key (one the gateway does not hold already) is refused with
        422 ``charges_unresolved`` while an off-session charge of the gateway younger than a day waits for the gateway's
        answer (more than 50 open overdue attempts do not refuse it: at most 50 are looked up a request, every payment found is
        settled at once); older ones that stay unknown end as ``key_replaced`` in the same transaction as the key, never
        before a refusal. Any earlier ask counts, the cron's own included, so an attempt beyond the first 50 looked up ends
        as ``key_replaced`` if it was asked earlier; a payment captured for it is found only by a person checking the gateway. The request holds the gateway's lock from
        here to its commit: while a card is being saved or charged it answers 409 ``provider_busy``.
        """
        request.env['liwan.entitlement.service']._liwan_require_external_comms()
        unknown = set(payload) - UPDATE_FIELDS
        if unknown:
            field = sorted(unknown)[0]
            raise ApiError(422, 'unknown_field', f"field {field!r} is not writable", field=field)
        if not set(payload) - {'remove_cards'}:
            raise ApiError(422, 'invalid', "no fields to update")
        provider = _offered_provider(provider_id)
        state = _parse_state(payload['state']) if 'state' in payload else provider.state
        remove_cards = _parse_remove_cards(payload['remove_cards']) if 'remove_cards' in payload else False
        values = _parse_credentials(provider, payload['credentials']) if 'credentials' in payload else {}
        country = _parse_account_country(provider, payload['account_country']) if 'account_country' in payload else None
        if state != 'disabled':
            _require_configured(provider, values)
        _hold_provider(provider)
        endable = _release_cards(provider, values, state, remove_cards)
        if values:
            _set_credentials(provider, values, endable)
        if country:
            provider._liwan_payments_set_account_country(country)
        if state != 'disabled':
            provider._liwan_payments_ensure_account_country()
        if state != provider.state:
            provider._liwan_payments_set_state(state)  # No card can be saved meanwhile: the request holds the gateway's lock.
        if state != 'disabled':
            _require_synced(provider)
        return dump_provider(provider)

    @http.route('/api/v1/payments/providers/<int:provider_id>/sync', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(PROVIDERS_MANAGE)
    def sync_provider(self, provider_id, **_):
        request.env['liwan.entitlement.service']._liwan_require_external_comms()
        provider = _offered_provider(provider_id)
        if provider.state == 'disabled':
            raise ApiError(422, 'provider_disabled', "switch the gateway to test or live first", field='state')
        _require_configured(provider)
        status = _sync(provider)
        return {'provider': dump_provider(provider), 'status': status}
