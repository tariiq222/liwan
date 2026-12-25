# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.controllers.hooks import refusing_self
from odoo.addons.liwan_payments.controllers.payer import (
    FEATURE,
    parse_id,
    reject_unknown_fields,
)
from odoo.addons.liwan_payments.controllers.statements import (
    open_statement,
    uniform_refusal,
)
from odoo.addons.liwan_payments.models.card_setup_service import (
    CardRefusal,
    CardSetupRefused,
)
from odoo.addons.liwan_payments.models.payment_token import CardRemovalFailed
from odoo.addons.liwan_payments.serializers.card import dump_card, dump_card_setup
from odoo.addons.liwan_platform.models.read_only_guard import assert_writable

SETUP_FIELDS = {'access_token', 'provider_id', 'consent'}
FINISH_FIELDS = {'access_token', 'provider_id', 'state', 'token_id'}
REMOVE_FIELDS = {'access_token'}
# What a signed state is made of: decimal digits, hex digits and dots.
STATE = re.compile(r'[0-9a-f.]{1,256}')
# A gateway token id is a short word of letters, digits, underscores and dashes; it is never put into a path unchecked.
GATEWAY_TOKEN_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
# The answer of each refusal of the card setup: its status and a fixed text, never the gateway's own.
REFUSALS = {
    CardRefusal.CONSENT_REQUIRED: (422, "agree to save the card first"),
    CardRefusal.CARDS_UNAVAILABLE: (422, "this payment gateway cannot save cards now"),
    CardRefusal.INVALID_STATE: (422, "the card setup is no longer valid; start it again"),
    CardRefusal.CARD_LOOKUP_FAILED: (422, "the gateway could not confirm the card"),
    CardRefusal.CARD_MISMATCH: (422, "this card does not belong to this setup"),
    CardRefusal.CARD_REFUSED: (422, "the card could not be saved"),
    CardRefusal.CARD_NOT_ACTIVE: (409, "the card is not confirmed yet"),
}


def _parse_text(payload, field, shape):
    """A text that fully matches ``shape``; being ASCII it can go to the constant-time comparisons."""
    value = payload.get(field)
    if not (isinstance(value, str) and shape.fullmatch(value)):
        raise ApiError(422, 'invalid', f'{field} must be a short text', field=field)
    return value


def _refused(error):
    status, message = REFUSALS[error.refusal]
    return ApiError(status, error.refusal.value, message)


class CardController(http.Controller):
    """The saved cards of a statement's customer: ``card-setups`` records the consent, ``cards`` finishes saving, ``remove`` deletes.

    The link of the statement authenticates them, like the routes of ``statements.py``, and each may reach the gateway, so
    each is counted against the smaller budget. The card number goes from the browser to the gateway and never through
    these routes (``card_setup_service.py``). Whether customers may save a new card is the company's ``statement_cards``;
    a saved card can always be removed.
    """

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/card-setups', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='write')
    def begin_statement_card(self, statement_id, **payload):
        statement = open_statement(statement_id, payload.get('access_token'), gateway=True)
        reject_unknown_fields(payload, SETUP_FIELDS)
        provider_id = parse_id(payload, 'provider_id')
        self._require_saving(statement)
        try:
            setup = request.env['liwan.payments.card.setup']._liwan_begin(statement, provider_id, payload.get('consent'))
        except CardSetupRefused as error:
            raise _refused(error) from error
        return dump_card_setup(setup)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/cards', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='write')
    def finish_statement_card(self, statement_id, **payload):
        statement = open_statement(statement_id, payload.get('access_token'), gateway=True)
        reject_unknown_fields(payload, FINISH_FIELDS)
        provider_id = parse_id(payload, 'provider_id')
        state = _parse_text(payload, 'state', STATE)
        token_id = _parse_text(payload, 'token_id', GATEWAY_TOKEN_ID)
        self._require_saving(statement)
        try:
            token = request.env['liwan.payments.card.setup']._liwan_finish(statement, provider_id, state, token_id)
        except CardSetupRefused as error:
            raise _refused(error) from error
        return {'card': dump_card(token)}

    @refusing_self
    @http.route(
        '/api/v1/public/payments/statements/<int:statement_id>/cards/<int:card_id>/remove', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @uniform_refusal
    @requires_feature(FEATURE, operation='write')
    def remove_statement_card(self, statement_id, card_id, **payload):
        statement = open_statement(statement_id, payload.get('access_token'), gateway=True)
        reject_unknown_fields(payload, REMOVE_FIELDS)
        card = request.env['liwan.payments.service']._liwan_statement_card(statement, card_id)
        try:
            # Asked first: the removal deletes at the gateway before it writes here.
            assert_writable(card, 'write', {'active': False})
            card._liwan_remove()
        except (CardRemovalFailed, LiwanAccessRule) as error:
            # The gateway kept the card, or the company is read-only: nothing changed here.
            raise ApiError(409, 'card_not_removed', "the card could not be removed; try again later") from error
        return {'removed': True}

    @staticmethod
    def _require_saving(statement):
        """Refuse a new card where the company does not let its customers save one, or no gateway of it can keep one."""
        if not request.env['liwan.payments.service']._liwan_statement_card_provider(statement):
            raise _refused(CardSetupRefused(CardRefusal.CARDS_UNAVAILABLE))
