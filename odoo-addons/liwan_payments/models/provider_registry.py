# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_payments.controllers.moyasar import RETURN_PATH, WEBHOOK_PATH
from odoo.addons.payment_paymob.const import API_MAPPING as PAYMOB_COUNTRIES


class LiwanPaymentsProviderRegistry(models.AbstractModel):
    """The gateways a tenant can connect, one definition per stock provider code.

    A provider addon adds its own definition by inheriting this model. ``credential_fields`` are
    the stock provider fields that hold the tenant's keys: they are written through the API and
    only their presence is ever read back. ``account_country`` is the stock field holding the
    country of the tenant's merchant account, its allowed country codes and the default.
    ``sync_method`` is the stock provider action that checks the keys against the gateway and
    prepares the account for the current mode. ``routes`` are the stock callback routes the
    gateway calls (``webhook``) and sends the payer back to (``return``); LiwanOS relays them to
    the provider's controllers unchanged (Moyasar's are LiwanOS's own, ``controllers/moyasar.py``).
    A gateway without ``account_country`` has one account currency (Moyasar: SAR). ``optional_credentials`` are
    credential fields a tenant may leave empty: the gateway is configured without them. ``saved_cards`` says
    whether the gateway can keep a payer's card for later off-session charges (``payment_token.py``,
    ``payments_charge_service.py``); every definition states it.
    """

    _name = 'liwan.payments.provider.registry'
    _description = 'LiwanOS payments provider registry'

    @api.model
    def _liwan_provider_definitions(self):
        return (
            {
                'code': 'paymob',
                'credential_fields': ('paymob_public_key', 'paymob_secret_key', 'paymob_hmac_key', 'paymob_api_key'),
                'account_country': {
                    'field': 'paymob_account_country_id', 'codes': tuple(sorted(PAYMOB_COUNTRIES)), 'default': 'SA',
                },
                'sync_method': 'action_sync_paymob_payment_methods',
                'routes': {'webhook': '/payment/paymob/webhook', 'return': '/payment/paymob/return'},
                'saved_cards': False,
            },
            {
                'code': 'moyasar',
                'credential_fields': ('moyasar_secret_key', 'moyasar_webhook_secret', 'moyasar_publishable_key'),
                'optional_credentials': ('moyasar_publishable_key',),
                'sync_method': 'action_check_moyasar_keys',
                'routes': {'webhook': WEBHOOK_PATH, 'return': RETURN_PATH},
                'saved_cards': True,
            },
        )

    @api.model
    def _liwan_provider_map(self):
        return {item['code']: item for item in self._liwan_provider_definitions()}
