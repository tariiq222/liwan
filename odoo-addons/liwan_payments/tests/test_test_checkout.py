# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A gateway in test mode takes no payments, unless the operator of the installation allows test checkouts."""
import hashlib
import json
import os
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanPayerCase
from .test_card_setup import CardSetupFixture
from .test_moyasar import (
    CHECKOUT_URL,
    HOOK,
    INVOICE_ID,
    TEST_KEY,
    WEBHOOK_SECRET,
    MoyasarFixture,
    moyasar_payment,
)
from .test_saved_cards import SavedCardCase
from odoo.addons.liwan_payments.models.payment_provider import TEST_CHECKOUT_VARIABLE
from odoo.addons.liwan_payments.models.payment_token import CardRefused

LINKS = '/api/v1/payments/links'
# ``None`` leaves the variable out of the environment.
OFF_VALUES = (None, '', '0', 'true', '1 ')


class CheckoutSwitchFixture:
    """The operator's variable, and the Moyasar gateway of ``MoyasarFixture`` in test mode as the product leaves it."""

    def switch(self, value):
        """The process environment with the operator's variable at ``value``, as a restarted Odoo would read it."""
        environment = {name: text for name, text in os.environ.items() if name != TEST_CHECKOUT_VARIABLE}
        if value is not None:
            environment[TEST_CHECKOUT_VARIABLE] = value
        return patch.dict(os.environ, environment, clear=True)

    @classmethod
    def put_in_test_mode(cls):
        cls.moyasar.sudo().write({
            'moyasar_secret_key': TEST_KEY, 'moyasar_publishable_key': 'pk_test_public', 'state': 'test', 'is_published': False,
        })


@tagged('post_install', '-at_install', 'liwan')
class TestTestCheckout(CheckoutSwitchFixture, MoyasarFixture, LiwanPayerCase):
    """The pay link, the payer's page and the webhook. The gateway was put in test mode before any variable was set."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()
        cls.put_in_test_mode()
        cls.paymob.sudo().write({'state': 'disabled', 'is_published': False})
        cls.admin.group_ids |= cls.env.ref('base.group_system') | cls.env.ref('account.group_account_invoice')

    def create_link(self):
        self.login_admin()
        response = self.api('POST', LINKS, json={'invoice_id': self.invoice.id})
        self.authenticate(None, None)  # Whoever pays has no session.
        return response

    def offered(self):
        return {option['provider_id'] for option in self.api('GET', self.summary_url()).json()['options']}

    def start(self):
        return self.api('POST', self.start_url(), json={
            'access_token': self.invoice.access_token, 'provider_id': self.moyasar.id, 'payment_method_id': self.card.id,
        })

    def assert_not_offered(self):
        link, start = self.create_link(), self.start()
        self.assertEqual((link.status_code, link.json()['code']), (422, 'no_gateway'))
        self.assertEqual(self.offered(), set())
        self.assertEqual((start.status_code, start.json()['code']), (422, 'payment_unavailable'))
        self.assertFalse(self.invoice.transaction_ids)

    def notify(self, live):
        return self.url_open(HOOK % 'webhook', headers={'Content-Type': 'application/json'}, data=json.dumps({
            'id': 'evt_1', 'type': 'payment_paid', 'live': live, 'account_name': 'merchant', 'secret_token': WEBHOOK_SECRET,
            'data': moyasar_payment(),
        }))

    def test_only_exactly_one_offers_a_gateway_in_test_mode(self):
        for value in OFF_VALUES:
            with self.subTest(value=value), self.switch(value):
                self.assert_not_offered()
        with self.switch('1'):
            self.assertEqual(self.create_link().status_code, 200)
            self.assertEqual(self.offered(), {self.moyasar.id})

    def test_removing_the_variable_stops_the_offer_whatever_is_published(self):
        with self.switch('1'):
            self.assertEqual(self.create_link().status_code, 200)
        self.assert_not_offered()
        self.moyasar.sudo().is_published = True
        self.assert_not_offered()

    def test_a_disabled_gateway_is_never_offered(self):
        self.moyasar.sudo().write({'state': 'disabled'})
        with self.switch('1'):
            self.assert_not_offered()

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_a_test_payment_runs_to_the_settled_invoice_and_a_live_event_is_refused(self):
        with self.switch('1'):
            self.answer_with({'id': INVOICE_ID, 'url': CHECKOUT_URL})
            started = self.start()
            self.assertEqual(started.status_code, 200, started.text)
            self.env.invalidate_all()
            tx = self.invoice.transaction_ids
            self.answer_with(self.moyasar_invoice(tx, [moyasar_payment()]))
            refused = self.notify(live=True)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'))
            self.env.invalidate_all()
            self.assertEqual((self.calls, tx.state), ([], 'draft'))
            self.assertEqual(self.notify(live=False).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((tx.state, tx.is_post_processed), ('done', True))
        self.assertIn(self.invoice.payment_state, ('in_payment', 'paid'))


@tagged('post_install', '-at_install', 'liwan')
class TestTestCheckoutCardSetup(CheckoutSwitchFixture, CardSetupFixture, LiwanPayerCase):

    def test_a_card_is_saved_at_a_gateway_in_test_mode_only_with_the_variable(self):
        self.put_in_test_mode()
        refused = self.begin()
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'cards_unavailable'))
        with self.switch('1'):
            self.assertEqual(self.begin().status_code, 200)


@tagged('post_install', '-at_install', 'liwan')
class TestTestCheckoutCharges(CheckoutSwitchFixture, SavedCardCase):
    """A saved card and the off-session charge a renewal makes, at a gateway in test mode."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.put_in_test_mode()

    def save_test_card(self):
        return self.save_card(key_fingerprint=hashlib.sha256(TEST_KEY.encode()).hexdigest())

    def patch_provider(self, **body):
        self.login_admin()
        response = self.api('PATCH', f'/api/v1/payments/providers/{self.moyasar.id}', json=body)
        self.env.invalidate_all()
        return response

    def test_a_card_is_saved_and_charged_with_the_variable(self):
        with self.switch('1'):
            card = self.save_test_card()
            self.assertEqual(self.charge()['state'], 'paid')
            self.assertEqual(self.charge(self.fresh_invoice(), card)['state'], 'paid')

    def test_no_card_is_saved_or_charged_without_the_variable(self):
        with self.assertRaises(CardRefused) as caught:
            self.save_test_card()
        self.assertEqual(caught.exception.reason, 'provider_disabled')
        with self.switch('1'):
            card = self.save_test_card()
        for token in (None, card):
            with self.subTest(named=bool(token)):
                result = self.charge(token=token)
                self.assertEqual((result['state'], result['reason']), ('refused', 'no_card'))
        self.assertEqual(self.gateway.sent, [])

    def test_an_open_attempt_is_not_sent_again_once_the_variable_is_removed(self):
        with self.switch('1'):
            self.save_test_card()
            attempt = self.open_attempt()
            self.assertTrue(self.service._liwan_charge_request(attempt))
        self.assertIsNone(self.service._liwan_charge_request(attempt))

    def test_only_a_change_that_strands_a_test_card_asks_to_remove_it(self):
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        with self.switch('1'):
            card = self.save_test_card()
            kept = self.patch_provider(credentials={'moyasar_publishable_key': 'pk_test_other'})
            self.assertEqual((kept.status_code, card.active), (200, True), kept.text)
            for body, code in (({}, 'cards_exist'), ({'remove_cards': True}, 'invalid')):
                with self.subTest(code=code):
                    refused = self.patch_provider(state='enabled', **body)
                    self.assertEqual((refused.status_code, refused.json()['code']), (422, code), refused.text)
        self.assertEqual((self.moyasar.state, card.active, self.gateway.count('DELETE', '/tokens/')), ('test', True, 0))
