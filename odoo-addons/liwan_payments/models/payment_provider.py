# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import os

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.const import REPLACEMENT_KEY
from odoo.addons.liwan_payments.models.access_service import PROVIDERS_MANAGE

# Set to exactly ``1`` in the environment of the Odoo process by the operator of a test installation (staging), and only there.
# The bring-up refuses it outside staging (deploy/release/bringup.py). Never a database setting.
TEST_CHECKOUT_VARIABLE = 'LIWAN_PAYMENTS_TEST_CHECKOUT'

_payment_provider_logger = logging.getLogger('odoo.addons.payment.models.payment_provider')

PAYMOB_INQUIRY = '/api/ecommerce/orders/transaction_inquiry'
_PAYMOB_LOG_CONTEXT = 'liwan_paymob_log'
_PAYMOB_INQUIRY_ERROR_CONTEXT = 'liwan_paymob_inquiry_error'
_PAYMOB_LOG_TOKEN = object()
_MOYASAR_WEBHOOK_CONTEXT = 'liwan_moyasar_verified_webhook'
_MOYASAR_WEBHOOK_TOKEN = object()
_MOYASAR_CHARGE_CONTEXT = 'liwan_moyasar_charge_outcome'
_MOYASAR_CHARGE_TOKEN = object()

# The most saved cards one request removes at the gateway; the tenant repeats the request for the rest.
CARD_REMOVAL_BATCH = 50
MANAGER_GROUP = 'liwan_payments.group_cap_payments_providers_manage'
# The scope of the advisory lock a gateway's saved cards and charges share (``_liwan_payments_hold_shared``).
PROVIDER_LOCK_SCOPE = 'liwan.payment.provider'


def test_checkout_allowed():
    """Whether this installation takes payments through a gateway in test mode."""
    return os.environ.get(TEST_CHECKOUT_VARIABLE) == '1'


class ChargesUnresolved(UserError):
    """The secret key cannot be replaced while an off-session charge of this gateway, started within a day, waits for its answer.

    The gateway answers a lookup of such a charge by the account behind the key: a key of another account would read
    "no such payment" for a payment that exists. The wait is bounded: an older charge is ended instead, together with the
    key write (``liwan.payments.service._liwan_charge_end_for_key_change``).
    """


# The fields that authenticate the gateway itself. Stock cofines only the secret key to system
# administrators and leaves the HMAC and API keys readable by any role holding the model's ACL
# row, so that role could read the key that signs a payment notification and forge a settled
# transaction. All three are system-only here, and the payments manager touches none of them
# through the ORM (issue #512): it writes them through `_liwan_payments_set_credentials` and
# reads only their presence, both elevated after a capability check, and the API only ever
# reports whether each one is set.
# At rest the keys are encrypted (audit AUDIT-041): the stock fields stay as computed views over
# the ciphertext columns below, so stock code that reads `provider.paymob_hmac_key` still gets the
# plaintext without being copied or overridden, and a database dump holds ciphertext only.
SECRET_PURPOSE = 'liwan_payments'
# Paymob's stock key fields and their ciphertext columns. The 19.0.1.6.0 migration moves stock's plain columns
# with this map, so it names the stock Paymob fields only.
ENCRYPTED_KEY_FIELDS = {
    'paymob_secret_key': 'liwan_paymob_secret_key_enc',
    'paymob_hmac_key': 'liwan_paymob_hmac_key_enc',
    'paymob_api_key': 'liwan_paymob_api_key_enc',
}
# Moyasar has no stock module: its key fields are LiwanOS's own (payment_provider_moyasar.py) and never had a plain column.
MOYASAR_ENCRYPTED_KEY_FIELDS = {
    'moyasar_secret_key': 'liwan_moyasar_secret_key_enc',
    'moyasar_webhook_secret': 'liwan_moyasar_webhook_secret_enc',
}
SEALED_KEY_FIELDS = {**ENCRYPTED_KEY_FIELDS, **MOYASAR_ENCRYPTED_KEY_FIELDS}


class PaymentProvider(models.Model):
    _name = 'payment.provider'
    _inherit = ['payment.provider', 'liwan.sealed.mixin']
    _liwan_sealed_fields = dict.fromkeys(SEALED_KEY_FIELDS.values(), SECRET_PURPOSE)

    liwan_paymob_secret_key_enc = fields.Char(groups='base.group_system', copy=False)
    liwan_paymob_hmac_key_enc = fields.Char(groups='base.group_system', copy=False)
    liwan_paymob_api_key_enc = fields.Char(groups='base.group_system', copy=False)
    # Stock's own columns stay in the table (its neutralize.sql writes them, and they exist before
    # this addon is installed) but stay empty: the fields are computed from the ciphertext columns.
    # One compute and inverse per field: Odoo protects the fields of a shared compute group while
    # an inverse runs, so a shared inverse would read the untouched keys as empty and clear them.
    paymob_secret_key = fields.Char(
        compute='_compute_paymob_secret_key', inverse='_inverse_paymob_secret_key', store=False, groups='base.group_system',
    )
    paymob_hmac_key = fields.Char(
        compute='_compute_paymob_hmac_key', inverse='_inverse_paymob_hmac_key', store=False, groups='base.group_system',
    )
    paymob_api_key = fields.Char(
        compute='_compute_paymob_api_key', inverse='_inverse_paymob_api_key', store=False, groups='base.group_system',
    )

    @api.depends('liwan_paymob_secret_key_enc')
    def _compute_paymob_secret_key(self):
        self._liwan_decrypt_key('paymob_secret_key')

    @api.depends('liwan_paymob_hmac_key_enc')
    def _compute_paymob_hmac_key(self):
        self._liwan_decrypt_key('paymob_hmac_key')

    @api.depends('liwan_paymob_api_key_enc')
    def _compute_paymob_api_key(self):
        self._liwan_decrypt_key('paymob_api_key')

    def _inverse_paymob_secret_key(self):
        self._liwan_encrypt_key('paymob_secret_key')

    def _inverse_paymob_hmac_key(self):
        self._liwan_encrypt_key('paymob_hmac_key')

    def _inverse_paymob_api_key(self):
        self._liwan_encrypt_key('paymob_api_key')

    def _liwan_decrypt_key(self, field):
        encrypted = SEALED_KEY_FIELDS[field]
        for provider in self:
            token = provider[encrypted]
            provider[field] = secret_box.decrypt(self.env, SECRET_PURPOSE, token) if token else False

    def _liwan_encrypt_key(self, field):
        encrypted = SEALED_KEY_FIELDS[field]
        for provider in self:
            plain = provider[field]
            provider[encrypted] = secret_box.encrypt(self.env, SECRET_PURPOSE, plain) if plain else False

    def _liwan_payments_definition(self):
        """The registry definition of this provider's code, or an empty dict when LiwanOS does not offer it."""
        self.ensure_one()
        return self.env['liwan.payments.provider.registry']._liwan_provider_map().get(self.code, {})

    def _liwan_payments_credentials_present(self):
        """``{field: bool}`` for each credential field: whether the tenant has entered it.

        The secret fields are system-only, so the presence check reads them elevated: the
        answer is one boolean per key, never the value, and it is the only thing the API returns.
        It reads the ciphertext column of a secret, so it never decrypts.
        """
        self.ensure_one()
        elevated = self.sudo()
        return {
            field: bool(elevated[SEALED_KEY_FIELDS.get(field, field)])
            for field in self._liwan_payments_definition()['credential_fields']
        }

    def _liwan_payments_set_credentials(self, values, endable=()):
        """Store the gateway's keys after the caller's capability check.

        The write is the only path into the secret fields. It elevates because those fields
        are system-only, and it is reachable only from the providers controller, which requires
        ``payments.providers.manage`` and the current company before calling it (issue #512).

        ``endable`` is what ``_liwan_payments_release_cards`` returned: the open off-session charges a new secret key
        ends as ``key_replaced``. They end here, on this transaction, just before the key is written, so the endings
        and the key commit or roll back together.

        :raise ChargesUnresolved: a charge to end is locked or was asked about a moment ago.
        """
        self.ensure_one()
        self.env['liwan.access.service']._liwan_require_capability(PROVIDERS_MANAGE)
        if self.company_id != self.env.company:
            raise AccessError(self.env._("This gateway belongs to another company."))
        elevated = self.sudo()
        if endable and elevated.env['liwan.payments.service']._liwan_charge_end_for_key_change(endable, self):
            raise self._liwan_payments_charges_unresolved()
        elevated.write(values)
        return True

    def _liwan_payments_charges_unresolved(self):
        return ChargesUnresolved(self.env._("A charge of this gateway still waits for its answer; replace the key later."))

    def _liwan_payments_missing_credentials(self):
        """The credential fields the tenant has not entered yet, leaving out the ones the gateway works without."""
        self.ensure_one()
        optional = self._liwan_payments_definition().get('optional_credentials', ())
        return [
            field for field, present in self._liwan_payments_credentials_present().items()
            if not present and field not in optional
        ]

    def _liwan_payments_configured(self):
        return not self._liwan_payments_missing_credentials()

    def _liwan_takes_payments(self):
        """Whether payers may pay with this gateway now: it is live, or in test mode on an installation that allows it.

        A payment in test mode still posts and reconciles a real payment entry, so a test card must never settle a real
        invoice: only the operator of a test installation allows it (``TEST_CHECKOUT_VARIABLE``). The one rule for the
        payer's options, saved cards and off-session charges. The tenant's outward policy must allow them too.
        """
        self.ensure_one()
        return self.env['liwan.entitlement.service']._liwan_may_act_outward() and (
            self.state == 'enabled' or (self.state == 'test' and test_checkout_allowed())
        )

    @api.model
    def _liwan_payments_require_outward(self):
        """Refuse gateway initiation, even when called without an API feature gate."""
        entitlement = self.env['liwan.entitlement.service']
        if not entitlement._liwan_may_act_outward():
            entitlement._liwan_require_external_comms()
            code = 'tenant_read_only'
            raise LiwanAccessRule(code, 'this tenant is read-only', status=403)

    @api.model
    def _liwan_payments_may_initiate(self):
        """The saved-card initiation gate; existing outcomes need no open application feature."""
        entitlement = self.env['liwan.entitlement.service']
        return entitlement._liwan_may_act_outward() and entitlement._liwan_feature_included('payments.enabled')

    @api.model
    def _liwan_payments_may_inquire_outcome(self):
        """An existing charge may be read after non-payment or expiry; Demo and full holds never send.

        This is an explicit lifecycle allowlist, so a future restore freeze remains closed. It grants no charge,
        resend, void or general gateway access: the transport also requires the private exact-payment read scope.
        """
        entitlement = self.env['liwan.entitlement.service']
        return entitlement._liwan_external_comms_allowed() and entitlement._liwan_effective_state() in (
            'active', 'payment_suspended', 'expired',
        )

    def _liwan_supports_saved_cards(self):
        """Whether this gateway can keep a payer's card and charge it later without the payer (the registry says)."""
        self.ensure_one()
        return bool(self._liwan_payments_definition().get('saved_cards'))

    def _liwan_payments_account_country(self):
        """The country code of the tenant's merchant account, or ``None`` when the gateway has none."""
        self.ensure_one()
        definition = self._liwan_payments_definition().get('account_country')
        return self[definition['field']].code if definition and self[definition['field']] else None

    def _liwan_payments_set_account_country(self, code):
        """Store the merchant account country; stock derives the provider currency from it."""
        self.ensure_one()
        definition = self._liwan_payments_definition()['account_country']
        country = self.env['res.country'].search([('code', '=', code)], limit=1)
        self.write({definition['field']: country.id})

    def _liwan_payments_ensure_account_country(self):
        """Give the merchant account its default country when the tenant has not chosen one."""
        self.ensure_one()
        definition = self._liwan_payments_definition().get('account_country')
        if definition and not self[definition['field']]:
            self._liwan_payments_set_account_country(definition['default'])

    def _liwan_payments_set_state(self, state):
        """Switch between ``disabled``, ``test`` and ``enabled``; only a live provider is published.

        As in stock, only a live gateway is published. Whether payers are offered this one is
        ``_liwan_takes_payments``, which leaves no trace here: the operator's variable for test
        checkouts takes effect, and stops, with the Odoo process, whatever was switched before.

        Stock ``write`` on a state change archives the provider's saved tokens, toggles its payment
        methods and the payment post-processing cron, all system-only models. The switch itself is
        elevated, after the caller's capability and the provider's company are checked here.
        """
        self.ensure_one()
        self.env['liwan.access.service']._liwan_require_capability(PROVIDERS_MANAGE)
        if self.company_id != self.env.company:
            raise AccessError(self.env._("This gateway belongs to another company."))
        self.sudo().write({'state': state, 'is_published': state == 'enabled'})

    def _liwan_payments_card_count(self):
        """How many active saved cards this gateway holds, counted on a cursor of its own (so committed removals show)."""
        self.ensure_one()
        with self.env.registry.cursor() as cursor:
            return self.env(cr=cursor)['payment.token'].search_count([('provider_id', '=', self.id)])

    def _liwan_payments_hold_shared(self):
        """Take this gateway's shared lock until the transaction ends; whether it was free.

        A saved card and a charge hold it, a change of the gateway's mode or keys holds it exclusively
        (``_liwan_payments_hold_exclusive``): one never runs inside the other. The lock is advisory, keyed by the
        gateway, so it does not touch the gateway's row.
        """
        self.ensure_one()
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock_shared(hashtext(%s), %s)', [PROVIDER_LOCK_SCOPE, self.id])
        return self.env.cr.fetchone()[0]

    def _liwan_payments_hold_exclusive(self):
        """Take this gateway's exclusive lock until the transaction ends; whether it was free (no card is being saved)."""
        self.ensure_one()
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s), %s)', [PROVIDER_LOCK_SCOPE, self.id])
        return self.env.cr.fetchone()[0]

    def _liwan_payments_committed_key_state(self):
        """``(takes payments, key fingerprint)`` of this gateway as committed now, read on a cursor of its own.

        Read under the shared lock, it is what a change will find: a change that committed before the lock was taken
        shows here, whatever the caller's own snapshot says.
        """
        self.ensure_one()
        self.env.flush_all()
        with self.env.registry.cursor() as cursor:
            provider = self.env(cr=cursor)['payment.provider'].browse(self.id)
            return provider._liwan_takes_payments(), provider._liwan_moyasar_key_fingerprint()

    def _liwan_payments_vet_new_key(self, values, state):
        """Check, before anything is removed or looked up with it, that the keys of a request suit the mode ``state`` and
        that the gateway accepts the new secret key (when the request carries one).

        :raise ValidationError: a key that is not for the target mode.
        :raise MoyasarError: the gateway does not accept the new secret key.
        """
        self.ensure_one()
        self._liwan_moyasar_check_modes(values, state)
        if 'moyasar_secret_key' in values:
            self._liwan_moyasar_check_key(values['moyasar_secret_key'])

    def _liwan_payments_release_cards(self, values, state, remove):
        """Free the saved cards of this gateway before a change that would strand them: its mode or its secret key.

        A change of the mode, or of the Moyasar secret key, strands every saved card: the cards are archived by stock, or
        the new key cannot delete them. With cards present and ``remove`` false nothing is done and the caller refuses
        the change. A secret key the gateway already holds replaces nothing and looks up nothing.
        With ``remove`` true the local checks run first (the keys that will be in force must match the target mode:
        nothing is removed for a request that cannot succeed), then at most ``CARD_REMOVAL_BATCH`` cards are removed with
        the keys still in force, one cursor per card that commits at once, so a later failure never restores a card the
        gateway already deleted.

        The caller's capability and the provider's company are checked here, then the work runs elevated (the gateway
        key and the token model are system-only). Nothing of the new keys is written and no charge is ended: the
        charges to end are returned for ``_liwan_payments_set_credentials``. Everything that can refuse runs
        before the first card is removed: the capability, the cards that need ``remove``, the keys against the target
        mode, the new secret key at the gateway itself and the open charges. The caller holds the gateway's exclusive
        lock (``_liwan_payments_hold_exclusive``), so no card is saved while the cards are counted, removed and the keys
        written.

        :param dict values: the credentials of the request, by field.
        :param str state: the mode the request leaves the gateway in.
        :return: ``(count, remaining, endable)``: the cards before, and after the removal (equal when nothing was
            removed), and the open charges to end with the key write (``_liwan_payments_set_credentials``).
        :raise ChargesUnresolved: a new secret key while an off-session charge waits for its answer.
        :raise ValidationError: a key that is not for the target mode.
        :raise MoyasarError: the gateway does not accept the new secret key (checked before any card is removed).
        :raise CardRemovalFailed: when the gateway could not delete a card.
        """
        self.ensure_one()
        if not self._liwan_supports_saved_cards():
            return 0, 0, []
        self.env['liwan.access.service']._liwan_require_capability(PROVIDERS_MANAGE)
        if self.company_id != self.env.company:
            raise AccessError(self.env._("This gateway belongs to another company."))
        elevated = self.sudo()
        secret_key = values.get('moyasar_secret_key')
        renewing = secret_key is not None
        if state == self.state and not renewing:
            return 0, 0, []
        count = elevated._liwan_payments_card_count()
        if count and not remove:
            return count, count, []
        vetted = False
        endable = []
        replacing = renewing and elevated._liwan_payments_committed_key_state()[1] != elevated._liwan_moyasar_fingerprint_of(secret_key)
        if replacing:
            service = elevated.env['liwan.payments.service']
            attempts = service._liwan_charge_open_attempts(elevated)
            if attempts:
                elevated._liwan_payments_vet_new_key(values, state)
                vetted = True
                waiting, endable = service._liwan_charge_clear_for_key_change(attempts, secret_key)
                if waiting:
                    raise self._liwan_payments_charges_unresolved()
        if not count:
            return 0, 0, endable
        if not vetted:
            elevated._liwan_payments_vet_new_key(values, state)
        if renewing:
            # A stored key the gateway refuses (replaced or revoked there) cannot delete a card: the new one, which the
            # gateway has just accepted, does, and only its own 204 counts (``_liwan_moyasar_delete_token``).
            elevated = elevated.with_context(**{REPLACEMENT_KEY: secret_key})
        # The removal precedes every write of a key: the stored key signs the DELETE, so a 404 means the gateway does not
        # know the token, never that the account behind a replaced key does not.
        for _card in range(CARD_REMOVAL_BATCH):
            with elevated.env.registry.cursor() as cursor:
                card = elevated.env(cr=cursor)['payment.token'].search([('provider_id', '=', self.id)], order='id', limit=1)
                if not card:
                    break
                card._liwan_remove()
        return count, elevated._liwan_payments_card_count(), endable

    def write(self, vals):
        """Bind an offered gateway to its payment journal as soon as it is switched on.

        Stock computes the journal only while a gateway is on and keeps it afterwards through the payment method
        line it creates on the first read. A gateway switched off before any payment was recorded would have no
        journal, and a payment already on its way could never be recorded. The line is created here instead.
        """
        result = super().write(vals)
        if vals.get('state') in ('test', 'enabled'):
            for provider in self.filtered(lambda p: p._liwan_payments_definition() and p.journal_id):
                provider._ensure_payment_method_line()
        return result

    def _toggle_post_processing_cron(self):
        """Keep the payment post-processing cron on while a transaction still waits for it.

        Stock switches the cron off with the last active gateway, but money that arrives after
        that (a payer who was already on the gateway page) or a post-processing that failed must
        still be confirmed, recorded and reconciled; the cron is the durable retry.
        """
        super()._toggle_post_processing_cron()
        cron = self.env.ref('payment.cron_post_process_payment_tx', raise_if_not_found=False)
        if cron and not cron.active and self.env['payment.transaction'].search_count(
            [('state', 'in', ('authorized', 'done')), ('is_post_processed', '=', False)], limit=1,
        ):
            cron.active = True

    def _liwan_payments_sync(self):
        """Check the stored keys against the gateway and prepare the account for the current mode.

        The stock Paymob action names the merchant's gateway integrations after the mode (test or
        live), so it must run again after every mode, key or country change. The Moyasar check
        (``action_check_moyasar_keys``) answers in the same stock notification shape.

        The check reads the gateway's keys to authenticate itself, and those fields are
        system-only (issue #512), so the check runs elevated after the caller's capability is
        verified by the controller. Nothing of the keys is returned or logged.

        :return: ``'synced'``, or ``'methods_missing'`` when the account lacks a payment method
            the provider needs (stock then leaves the account unprepared).
        """
        self.ensure_one()
        self._liwan_payments_require_outward()
        elevated = self.sudo()
        notification = getattr(elevated, elevated._liwan_payments_definition()['sync_method'])()
        return 'methods_missing' if notification['params'].get('type') == 'warning' else 'synced'

    def _liwan_payments_check_request(self, method, endpoint):
        """Authorize this exact request in this environment; it never performs transport."""
        entitlement = self.env['liwan.entitlement.service']
        scope = self.env.context.get(_MOYASAR_WEBHOOK_CONTEXT)
        webhook_inquiry = (
            self.code == 'moyasar' and method == 'GET'
            and isinstance(scope, tuple) and scope == (_MOYASAR_WEBHOOK_TOKEN, self.id, endpoint)
            and self._liwan_payments_may_inquire_outcome()
        )
        charge_scope = self.env.context.get(_MOYASAR_CHARGE_CONTEXT)
        charge_inquiry = (
            self.code == 'moyasar' and method == 'GET'
            and isinstance(charge_scope, tuple) and charge_scope == (_MOYASAR_CHARGE_TOKEN, self.id, endpoint)
            and self._liwan_payments_may_inquire_outcome()
        )
        if webhook_inquiry or charge_inquiry:
            # Only verified callbacks or the resolver of a registered offline attempt mint these exact read scopes.
            entitlement._liwan_require_external_comms()
        else:
            self._liwan_payments_require_outward()
            if self.code == 'moyasar' and not entitlement._liwan_feature_included('payments.enabled'):
                code = 'feature_disabled'
                raise LiwanAccessRule(code, 'payments are disabled', status=403)

    def _send_api_request(self, method, endpoint, **kwargs):
        """Authorize Moyasar against both local restrictions and the policy committed at the send decision.

        The fresh cursor's read is the ordering point: a closure committed before that read wins. No lock spans
        the network; a later closure cannot revoke a request already authorized/in flight. Unknown outcomes retain
        their existing receipt and are never blindly retried. Caller-local denial always wins, including uncommitted
        restrictions. A separate cursor also avoids waiting on a profile row the caller's own transaction changed.

        Paymob retains its existing policy and redacted logging, including the nested token exchange.
        """
        self._liwan_payments_check_request(method, endpoint)
        if self.code == 'moyasar':
            with self.env.registry.cursor() as cursor:
                committed = self.with_env(self.env(cr=cursor))
                committed._liwan_payments_check_request(method, endpoint)
        if self.code != 'paymob':
            return super()._send_api_request(method, endpoint, **kwargs)
        markers = {_PAYMOB_LOG_CONTEXT: _PAYMOB_LOG_TOKEN}
        if endpoint == PAYMOB_INQUIRY:
            markers[_PAYMOB_INQUIRY_ERROR_CONTEXT] = _PAYMOB_LOG_TOKEN
        provider = self.with_context(**markers)
        return super(PaymentProvider, provider)._send_api_request(method, endpoint, **kwargs)

    def _log_request(self, method, url, payload, *, reference=None):
        """Log the provider only: a Paymob payload holds the keys, the payer's details or both."""
        if self.env.context.get(_PAYMOB_LOG_CONTEXT) is _PAYMOB_LOG_TOKEN:
            _payment_provider_logger.info('Sending a Paymob API request for provider %s.', self.id)
            return
        super()._log_request(method, url, payload, reference=reference)

    def _parse_response_error(self, response):
        """Report the reconciliation inquiry's rejection by status, and keep every other error text.

        Stock may log an exception while parsing a rejected response, and Paymob's own parser
        returns its body, so an inquiry never repeats it. Every other Paymob call, the intention
        creation included, keeps the stock answer a payer already sees.
        """
        if self.env.context.get(_PAYMOB_INQUIRY_ERROR_CONTEXT) is _PAYMOB_LOG_TOKEN:
            return str(response.status_code)
        return super()._parse_response_error(response)

    def _log_response(self, response, *, reference=None):
        """Log only the provider id and the numeric HTTP status for every Paymob answer.

        Stock ``_log_response`` writes the gateway's reason phrase, URL and body for every non-ok
        response, and a successful Paymob answer carries a client secret or an access token, so
        every Paymob call is reduced to the provider id and the numeric HTTP status, whatever it
        was and however it ended. A provider other than Paymob goes to stock unchanged. Regression
        evidence: ``test_a_rejected_gateway_check_logs_provider_and_status_but_no_gateway_text``
        and ``test_the_checkout_start_logs_no_payer_data_or_client_secret``.
        """
        if self.env.context.get(_PAYMOB_LOG_CONTEXT) is _PAYMOB_LOG_TOKEN:
            _payment_provider_logger.info('Paymob API returned HTTP %s for provider %s.',
                                          response.status_code, self.id)
            return
        super()._log_response(response, reference=reference)
