# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import consteq, hmac, urls

_logger = logging.getLogger(__name__)

# How long the browser has to enter the card and pass the bank's check after the setup began.
STATE_LIFETIME = timedelta(minutes=30)
STATE_TIME_FORMAT = '%Y%m%d%H%M%S'
STATE_SEPARATOR = '.'
SIGNED_SEPARATOR = '|'
# The signed fields: the ids of the partner, the provider and the company, and the consent and expiry times.
STATE_FIELDS = 5
# The scope of the state's signature, so no other signature of this database can stand in for it.
HMAC_SCOPE = 'liwan_payments.card_setup'
# Where the gateway sends the browser after the bank's check. The address carries nothing of the document: the pay page
# that serves it restores its own statement and access token from the browser's storage.
CARD_RETURN_PATH = '/pay/cards/return'
# The gateway token's metadata key that holds the state the browser was given; it ties the token to this setup.
METADATA_KEY = 'liwan_setup'
GATEWAY_TOKEN_ACTIVE = 'active'
# What a failed request to the gateway raises: a refusal or an unreachable gateway (ValidationError), or a body
# that is not JSON (ValueError).
GATEWAY_FAILURES = (ValidationError, ValueError)


class CardRefusal(StrEnum):
    """Why a card setup cannot go on; the value is the stable answer code."""

    CONSENT_REQUIRED = 'consent_required'
    CARDS_UNAVAILABLE = 'cards_unavailable'
    INVALID_STATE = 'invalid_state'
    CARD_LOOKUP_FAILED = 'card_lookup_failed'
    CARD_MISMATCH = 'card_mismatch'
    CARD_NOT_ACTIVE = 'card_not_active'
    CARD_REFUSED = 'card_refused'


class CardSetupRefused(UserError):
    """The card setup cannot go on; ``refusal`` says why."""

    def __init__(self, refusal):
        super().__init__(refusal.value)
        self.refusal = refusal


class CardSetup(NamedTuple):
    """What the browser needs to send the card to the gateway: the provider, the signed state and the return address."""

    provider: models.BaseModel
    state: str
    callback_url: str


class LiwanPaymentsCardSetup(models.AbstractModel):
    """Saving a payer's card in two steps, with no table between them.

    The card number goes from the browser to the gateway with the tenant's publishable key and never reaches
    LiwanOS. ``_liwan_begin`` records the payer's consent in a signed state (the database secret signs the partner,
    the provider, the company and the two times) that the browser sends to the gateway as the token's metadata.
    ``_liwan_finish`` accepts a gateway token only when the gateway itself, asked with the tenant's secret key,
    reports it active and carrying that same state: a token id alone, or a state made for another partner, can
    never attach a card. The document is the statement (``liwan.payments.statement``) whose access token a public route
    already checked: its partner, its company and its base address are all this service reads.
    """

    _name = 'liwan.payments.card.setup'
    _description = 'LiwanOS payments card setup'

    @api.model
    def _liwan_begin(self, document, provider_id, consent):
        """Record the payer's consent and answer what the browser sends the gateway.

        :param consent: must be the boolean ``True``; no other value counts as consent.
        :raise CardSetupRefused: ``consent_required``, or ``cards_unavailable`` when no gateway of the
            document's company takes payments and saves cards with a publishable key.
        """
        if consent is not True:
            raise CardSetupRefused(CardRefusal.CONSENT_REQUIRED)
        provider = self._liwan_provider(document, provider_id)
        if not provider.moyasar_publishable_key:
            raise CardSetupRefused(CardRefusal.CARDS_UNAVAILABLE)
        now = fields.Datetime.now()
        state = self._liwan_sign_state(document.partner_id, provider, document.company_id, now, now + STATE_LIFETIME)
        return CardSetup(provider, state, self._liwan_callback_url(document))

    @api.model
    def _liwan_finish(self, document, provider_id, state, token_id):
        """Save the card the gateway reports for this setup; a replay returns the card already saved.

        :return: the saved ``payment.token`` (elevated).
        :raise CardSetupRefused: ``cards_unavailable``, ``invalid_state``, ``card_lookup_failed``,
            ``card_mismatch``, ``card_not_active`` or ``card_refused``.
        """
        provider = self._liwan_provider(document, provider_id)
        consent_at = self._liwan_read_state(state, document, provider)
        gateway_token = self._liwan_fetch_token(provider, token_id, state)
        try:
            # Elevated: the payer has no session and ``payment.token`` is system-only; the model validates the card.
            return self.env['payment.token'].sudo()._liwan_save_card(document.partner_id, provider, gateway_token, consent_at)
        except UserError as error:
            _logger.warning('Provider %s refused to save a card: %s', provider.id, type(error).__name__)
            raise CardSetupRefused(CardRefusal.CARD_REFUSED) from error

    @api.model
    def _liwan_provider(self, document, provider_id):
        """The gateway the document's company may use that takes payments and saves cards; anything else is ``cards_unavailable``."""
        # Filtered here, not searched by id: a huge integer would overflow the database column.
        provider = self._liwan_providers(document).filtered(lambda candidate: candidate.id == provider_id)
        if not provider:
            raise CardSetupRefused(CardRefusal.CARDS_UNAVAILABLE)
        return provider

    @api.model
    def _liwan_providers(self, document):
        """The gateways of the document's company that take payments and save cards (elevated).

        The document's own company only, not a parent's: the saved card takes the provider's company, and a charge
        accepts a card of exactly the invoice's company.
        """
        # Elevated: the payer has no session and the provider's ACL (and its key fields) is system-only, as in the payer service.
        return self.env['payment.provider'].sudo().search([
            ('company_id', '=', document.company_id.id),
        ]).filtered(lambda provider: provider._liwan_takes_payments() and provider._liwan_supports_saved_cards())

    @api.model
    def _liwan_callback_url(self, document):
        """The return address of every setup: the base address and ``CARD_RETURN_PATH``, no query, no access token."""
        return urls.urljoin(document.get_base_url(), CARD_RETURN_PATH)

    @api.model
    def _liwan_sign_state(self, partner, provider, company, consent_at, expires_at):
        parts = [
            str(partner.id), str(provider.id), str(company.id),
            consent_at.strftime(STATE_TIME_FORMAT), expires_at.strftime(STATE_TIME_FORMAT),
        ]
        return STATE_SEPARATOR.join([*parts, self._liwan_signature(parts)])

    @api.model
    def _liwan_signature(self, parts):
        # Elevated: the database secret sits in a system-only parameter, and the payer has no session.
        return hmac(self.env(su=True), HMAC_SCOPE, SIGNED_SEPARATOR.join(parts))

    @api.model
    def _liwan_read_state(self, state, document, provider):
        """The consent time of a state this server signed for this document's partner and company, not yet expired.

        :param str state: ASCII text, as the route checks.
        :raise CardSetupRefused: ``invalid_state`` for a malformed, tampered, foreign or expired state.
        """
        invalid = CardSetupRefused(CardRefusal.INVALID_STATE)
        *parts, signature = state.split(STATE_SEPARATOR)
        if len(parts) != STATE_FIELDS or not consteq(signature, self._liwan_signature(parts)):
            raise invalid
        partner_id, provider_id, company_id, consent, expires = parts
        if (partner_id, provider_id, company_id) != (str(document.partner_id.id), str(provider.id), str(document.company_id.id)):
            raise invalid
        if datetime.strptime(expires, STATE_TIME_FORMAT) <= fields.Datetime.now():
            raise invalid
        return datetime.strptime(consent, STATE_TIME_FORMAT)

    @api.model
    def _liwan_fetch_token(self, provider, token_id, state):
        """The gateway token as the gateway reports it, once it is active and carries ``state``.

        :raise CardSetupRefused: ``card_lookup_failed``, ``card_mismatch`` or ``card_not_active``.
        """
        try:
            gateway_token = provider._liwan_moyasar_fetch_token(token_id)
        except GATEWAY_FAILURES as error:
            # The gateway's text can repeat the card: the log keeps the provider and the error class only.
            _logger.warning('Provider %s gave no card for a setup: %s', provider.id, type(error).__name__)
            raise CardSetupRefused(CardRefusal.CARD_LOOKUP_FAILED) from error
        if not isinstance(gateway_token, dict):
            raise CardSetupRefused(CardRefusal.CARD_LOOKUP_FAILED)
        metadata = gateway_token.get('metadata')
        linked = metadata.get(METADATA_KEY) if isinstance(metadata, dict) else None
        if gateway_token.get('id') != token_id or not (isinstance(linked, str) and linked.isascii() and consteq(linked, state)):
            raise CardSetupRefused(CardRefusal.CARD_MISMATCH)
        if gateway_token.get('status') != GATEWAY_TOKEN_ACTIVE:
            raise CardSetupRefused(CardRefusal.CARD_NOT_ACTIVE)
        return gateway_token
