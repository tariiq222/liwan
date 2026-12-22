# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo.addons.liwan_payments.models.card_setup_service import METADATA_KEY

NOT_DIGIT = re.compile(r'\D')
LAST_DIGITS = 4


def dump_card_setup(setup):
    """What the browser needs to send the card to the gateway; no secret key and no card data of the payer."""
    return {
        'provider_id': setup.provider.id,
        'publishable_key': setup.provider.moyasar_publishable_key,
        'callback_url': setup.callback_url,
        'state': setup.state,
        'metadata': {METADATA_KEY: setup.state},
    }


def dump_card(token):
    """A saved card as the payer sees it: its brand and last four digits, never the gateway's token id."""
    return {
        'id': token.id,
        'brand': token.payment_method_id.code or 'card',
        'last_four': NOT_DIGIT.sub('', token.payment_details or '')[-LAST_DIGITS:],
    }
