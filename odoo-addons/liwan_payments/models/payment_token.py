# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import LockError, UserError, ValidationError

from .payment_provider_moyasar import LAST_FOUR, MoyasarError, is_text

_logger = logging.getLogger(__name__)

# What ``provider_ref`` holds once the gateway no longer knows the token, so the gateway's id does not outlive it here.
REMOVED_REF = 'removed:%s'
# The stock payment method a card brand is saved under; every other brand is a plain card.
CARD_METHOD = 'card'


class CardRefused(UserError):
    """The gateway's card cannot be saved for this payer; ``reason`` is a stable code, never the gateway's text.

    Reasons: ``consent_required``, ``not_supported`` (the provider keeps no cards), ``provider_disabled``,
    ``invalid_card`` (the answer is not a card of the documented shape), ``not_active`` (the gateway has not
    activated it, or it was removed here), ``other_owner`` (the gateway token belongs to another customer),
    ``provider_busy`` (the gateway's mode or keys are being changed), ``provider_changed`` (its secret key is not the
    one that fetched the token).
    """

    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


class CardRemovalFailed(UserError):
    """The card could not be removed: the gateway still holds it (or it is being used right now), so it is kept here."""


class PaymentToken(models.Model):
    """A card the payer let LiwanOS keep at the gateway for later charges without the payer (off-session).

    ``provider_ref`` is the gateway's token id, a reference to a card the gateway holds, never card data: no card
    number, expiry or security code is stored or logged anywhere. ``payment_details`` is the last four digits.
    The only creator is ``_liwan_save_card``, which records the payer's consent.
    """

    _inherit = 'payment.token'

    # When the payer agreed to keep this card for later charges; the one proof of the consent.
    liwan_consent_at = fields.Datetime(copy=False, readonly=True)

    _liwan_provider_ref_uniq = models.Constraint(
        'unique(provider_id, provider_ref)', 'A gateway token belongs to one saved card.',
    )

    @api.constrains('liwan_consent_at', 'provider_id')
    def _check_consent_recorded(self):
        """A card of an offered gateway cannot exist without the payer's recorded consent."""
        offered = self.env['liwan.payments.provider.registry']._liwan_provider_map()
        for token in self:
            if token.provider_id.code in offered and not token.liwan_consent_at:
                raise ValidationError(self.env._("A saved card needs the payer's recorded consent."))

    @api.model
    def _liwan_save_card(self, partner, provider, gateway_token, consent_at):
        """Keep the card the payer just saved at the gateway, with the time of the payer's consent.

        The one way a saved card is created. ``gateway_token`` is what ``provider._liwan_moyasar_fetch_token`` returned
        for the token id the browser got from the gateway, fetched with the tenant's own secret key: nothing the
        payer sent is trusted. A gateway token belongs to exactly one customer: saving it again for the same customer
        returns the card already kept, saving it for another one is refused.

        The gateway's shared lock is taken first and its state and secret key are read again under it: a change of the
        gateway's mode or keys never runs beside a save, and a token fetched with another key than the one now in
        force (the gateway's account changed meanwhile) is refused, so no card outlives the key that can delete it.

        The caller runs on an elevated environment: this model is system-only for writes.

        :param partner: the customer the card belongs to.
        :param provider: the gateway that holds the token; it takes payments and its code must keep cards.
        :param dict gateway_token: ``id``, ``status`` (must be ``active``), ``brand``, ``last_four`` and ``key_fingerprint``.
        :param datetime consent_at: when the payer agreed.
        :return: the saved card.
        :raise CardRefused: with a stable ``reason``.
        """
        partner.ensure_one()
        provider.ensure_one()
        if not isinstance(consent_at, datetime):
            raise CardRefused(self.env._("The payer's consent is required to save a card."), 'consent_required')
        if not provider._liwan_supports_saved_cards():
            raise CardRefused(self.env._("This gateway does not keep cards."), 'not_supported')
        if not provider._liwan_payments_hold_shared():
            raise CardRefused(self.env._("This gateway is being changed; try again in a moment."), 'provider_busy')
        takes_payments, key_fingerprint = provider._liwan_payments_committed_key_state()
        if not takes_payments:
            raise CardRefused(self.env._("This gateway is not live."), 'provider_disabled')
        if not (
            isinstance(gateway_token, dict) and is_text(gateway_token.get('id')) and is_text(gateway_token.get('brand'))
            and isinstance(gateway_token.get('last_four'), str) and LAST_FOUR.fullmatch(gateway_token['last_four'])
        ):
            raise CardRefused(self.env._("The gateway's answer is not a card."), 'invalid_card')
        if gateway_token.get('key_fingerprint') != key_fingerprint:
            raise CardRefused(self.env._("The gateway's key changed; the card must be saved again."), 'provider_changed')
        if gateway_token.get('status') != 'active':
            raise CardRefused(self.env._("The card is not active at the gateway."), 'not_active')
        reference = gateway_token['id']
        # Two saves of one gateway token wait for each other, so the second finds the first's card.
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtext('liwan.payment.token'), hashtext(%s))", [f'{provider.id}:{reference}'],
        )
        existing = self.with_context(active_test=False).search([
            ('provider_id', '=', provider.id), ('provider_ref', '=', reference),
        ], limit=1)
        if existing:
            if existing.partner_id.commercial_partner_id != partner.commercial_partner_id:
                raise CardRefused(self.env._("This card belongs to another customer."), 'other_owner')
            if not existing.active:
                raise CardRefused(self.env._("This card was removed."), 'not_active')
            return existing
        return self.create({
            'provider_id': provider.id,
            'partner_id': partner.id,
            'provider_ref': reference,
            'payment_details': gateway_token['last_four'],
            'payment_method_id': self._liwan_card_method(provider, gateway_token['brand']).id,
            'liwan_consent_at': consent_at,
        })

    @api.model
    def _liwan_card_method(self, provider, brand):
        """The stock payment method of the provider that names the brand (mada), else its plain card method."""
        methods = provider.payment_method_ids
        method = methods.filtered(lambda item: item.code == brand.lower())[:1] or methods.filtered(
            lambda item: item.code == CARD_METHOD,
        )[:1]
        if not method:
            raise CardRefused(self.env._("This gateway has no card payment method."), 'not_supported')
        return method

    def _handle_archiving(self):
        """Delete each saved card at the gateway before stock archives it, whatever archives it.

        Stock calls this, elevated, before every ``active = False`` write: our own removal, a change of the gateway's
        mode, a payment method being deactivated and the privacy erase. A card is archived only once the gateway no
        longer holds it, and its gateway id and last digits are replaced, so no archived row names a gateway token.

        :raise CardRemovalFailed: when the gateway could not delete a card; nothing is archived.
        """
        super()._handle_archiving()
        for token in self:
            token._liwan_forget_at_gateway()

    def _liwan_forget_at_gateway(self):
        """Delete this card at the gateway (a token it does not know counts as deleted), then drop its gateway id.

        A no-op for a gateway that keeps no cards.

        :raise CardRemovalFailed: when the gateway refuses or cannot be reached, or the card is in use right now.
        """
        self.ensure_one()
        provider = self.provider_id
        if not provider._liwan_supports_saved_cards():
            return
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise CardRemovalFailed(self.env._("This card is in use right now; try again in a moment.")) from error
        try:
            provider._liwan_moyasar_delete_token(self.provider_ref)
        except MoyasarError as error:
            _logger.warning('Removing a saved card failed at provider %s (HTTP %s).', provider.id, error.status)
            raise CardRemovalFailed(self.env._("The gateway could not remove this card; it is kept.")) from error
        self.write({'provider_ref': REMOVED_REF % self.id, 'payment_details': False})

    def _liwan_remove(self):
        """Remove each card at the gateway first, then here; a gateway failure changes nothing here.

        Archiving deletes the token at the gateway first (``_handle_archiving``), so it can no longer be charged, and
        replaces the card's gateway id and clears its last digits, so neither outlives the card here. The row is never
        deleted: a charge under way may reference it. The caller runs on an elevated environment (the gateway
        key and this model are system-only).

        :raise CardRemovalFailed: when the gateway refuses or cannot be reached, or the card is in use right now.
        """
        for token in self:
            token._liwan_remove_one()
        return True

    def _liwan_remove_one(self):
        self.ensure_one()
        if not self.provider_id._liwan_supports_saved_cards():
            raise CardRemovalFailed(self.env._("This gateway does not keep cards."))
        if self.active:
            self.write({'active': False})  # The archiving hook deletes at the gateway and drops the id.
        else:
            self._liwan_forget_at_gateway()  # An archived row is not covered by the hook.
