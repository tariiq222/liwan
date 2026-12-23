# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_payments.controllers.hooks import refusing_self
from odoo.addons.liwan_payments.controllers.payer import (
    FEATURE,
    INVOICE,
    ORDER,
    _document_for,
    _parse_id,
)
from odoo.addons.liwan_payments.models.card_setup_service import (
    CardRefusal,
    CardSetupRefused,
)
from odoo.addons.liwan_payments.serializers.card import dump_card, dump_card_setup

SETUP_FIELDS = {'access_token', 'provider_id', 'consent'}
FINISH_FIELDS = {'access_token', 'provider_id', 'state', 'token_id'}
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


def _reject_unknown_fields(payload, accepted):
    unknown = set(payload) - accepted
    if unknown:
        # A lone surrogate in the name could not be encoded into the answer.
        field = sorted(unknown)[0].encode(errors='replace').decode()
        raise ApiError(422, 'unknown_field', f"field {field!r} is not accepted", field=field)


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
    """The anonymous payer saves a card in two steps: ``card-setups`` records the consent, ``cards`` finishes it.

    Both authenticate like the pay routes: the document's access token, no session. The card number goes from the
    browser to the gateway and never through these routes (``card_setup_service.py``).
    """

    @refusing_self
    @http.route(
        '/api/v1/public/payments/invoices/<int:document_id>/card-setups', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def begin_invoice_card(self, document_id, **payload):
        return self._begin(INVOICE, document_id, payload)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/orders/<int:document_id>/card-setups', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def begin_order_card(self, document_id, **payload):
        return self._begin(ORDER, document_id, payload)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/invoices/<int:document_id>/cards', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def finish_invoice_card(self, document_id, **payload):
        return self._finish(INVOICE, document_id, payload)

    @refusing_self
    @http.route(
        '/api/v1/public/payments/orders/<int:document_id>/cards', type='json2', auth='public',
        methods=['POST'], readonly=False, save_session=False,
    )
    @api_handler
    @requires_feature(FEATURE, operation='write')
    def finish_order_card(self, document_id, **payload):
        return self._finish(ORDER, document_id, payload)

    @staticmethod
    def _begin(model, document_id, payload):
        _reject_unknown_fields(payload, SETUP_FIELDS)
        document = _document_for(model, document_id, payload.get('access_token'))
        provider_id = _parse_id(payload, 'provider_id')
        if request.env['liwan.payments.payer']._liwan_status(document) != 'payable':
            raise ApiError(409, 'not_payable', "nothing needs to be paid now")
        try:
            setup = request.env['liwan.payments.card.setup']._liwan_begin(document, provider_id, payload.get('consent'))
        except CardSetupRefused as error:
            raise _refused(error) from error
        return dump_card_setup(setup)

    @staticmethod
    def _finish(model, document_id, payload):
        _reject_unknown_fields(payload, FINISH_FIELDS)
        document = _document_for(model, document_id, payload.get('access_token'))
        provider_id = _parse_id(payload, 'provider_id')
        state = _parse_text(payload, 'state', STATE)
        token_id = _parse_text(payload, 'token_id', GATEWAY_TOKEN_ID)
        try:
            token = request.env['liwan.payments.card.setup']._liwan_finish(document, provider_id, state, token_id)
        except CardSetupRefused as error:
            raise _refused(error) from error
        return {'card': dump_card(token)}
