# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import hashlib
import os
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import requests
from psycopg2 import IntegrityError
from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .common import LiwanPayerCase, company_values
from .test_gateway_callbacks import captured_logs
from .test_moyasar import (
    CARD_NAME,
    CARD_NUMBER,
    CREDENTIALS,
    LIVE_KEY,
    PROVIDER_SECRET,
    TEST_KEY,
    WEBHOOK_SECRET,
    MoyasarFixture,
    Response,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.secret_box import KEY_ID_ENV, KEYS_ENV
from odoo.addons.liwan_payments.controllers.providers import _hold_provider
from odoo.addons.liwan_payments.models.payer_service import (
    OPEN_CHECKOUT,
    UNRESOLVED_CHARGE,
    CheckoutOpen,
    charge_unresolved,
    checkout_open,
)
from odoo.addons.liwan_payments.models.payment_provider_moyasar import MoyasarError
from odoo.addons.liwan_payments.models.payment_token import (
    CardRefused,
    CardRemovalFailed,
)
from odoo.addons.liwan_payments.models.payments_charge_service import (
    CRON_RESOLVE_AFTER,
    ENDED_RESOLVE_EVERY,
    ENDED_RESOLVE_FOR,
    FRESH_ATTEMPT,
    KEY_CHANGE_LOOKUP_BATCH,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

TOKEN_ID = 'token_9f8e7d6c5b4a'
OTHER_TOKEN_ID = 'token_0a1b2c3d4e5f'
CONSENT = datetime(2026, 12, 22, 10, 0, 0)
# What the provider's fingerprint of its secret key is, as a token fetched with it carries.
LIVE_FINGERPRINT = hashlib.sha256(LIVE_KEY.encode()).hexdigest()
PAGE = 'https://3ds.example.test/pages/secret-page'
LOGGERS = (
    'odoo.addons.liwan_payments',
    'odoo.addons.payment',
    'odoo.addons.account_payment',
    'odoo.addons.payment.models.payment_provider',
)


def gateway_token(token_id=TOKEN_ID, status='active', brand='visa', last_four='1111', metadata=None, **extra):
    """A token as ``_liwan_moyasar_fetch_token`` returns it, fetched with the live key the fixtures give the provider."""
    return {
        'id': token_id, 'status': status, 'brand': brand, 'last_four': last_four,
        'metadata': {} if metadata is None else metadata, 'key_fingerprint': LIVE_FINGERPRINT, **extra,
    }


def token_answer(token_id=TOKEN_ID, **overrides):
    """A token as Moyasar's ``GET /tokens/{id}`` answers: with the card holder's name and expiry too."""
    return {
        **gateway_token(token_id), 'name': CARD_NAME, 'month': '12', 'year': '2030', 'funding': 'credit',
        'country': 'SA', **overrides,
    }


def payment_for(body, status='paid', **overrides):
    """The payment Moyasar answers for the charge request ``body``."""
    return {
        'id': body['given_id'], 'status': status, 'amount': body['amount'], 'currency': body['currency'],
        'description': PROVIDER_SECRET, 'metadata': body['metadata'],
        'source': {'type': 'token', 'name': CARD_NAME, 'number': CARD_NUMBER, 'message': PROVIDER_SECRET},
        **overrides,
    }


# The body of a successful answer that is not JSON.
UNREADABLE = object()


def payment_of(attempt, status='paid', **overrides):
    """The payment Moyasar holds for an off-session attempt, as ``GET /payments/{given_id}`` answers."""
    body = {
        'given_id': attempt.liwan_given_id, 'amount': 11500, 'currency': 'SAR',
        'metadata': {'liwan_reference': attempt.reference},
    }
    return payment_for(body, status, **overrides)


class FakeGateway:
    """Moyasar at the transport: every request is recorded as ``(method, path, json)`` and answered by its route.

    A route is ``(method, path prefix)`` mapped to ``function(path, body) -> (status, body)``; the longest prefix wins.
    A function may raise a ``requests`` exception, as an unreachable gateway does.
    """

    def __init__(self):
        self.sent = []
        self.last_post = None  # The body of the latest charge request, kept when ``sent`` is cleared.
        self.auths = []
        self.routes = {}

    def __call__(self, method, url, **kwargs):
        path = url.split('/v1', 1)[1]
        body = kwargs.get('json')
        self.sent.append((method, path, body))
        if (method, path) == ('POST', '/payments'):
            self.last_post = body
        self.auths.append(kwargs.get('auth'))
        candidates = [key for key in self.routes if key[0] == method and path.startswith(key[1])]
        if not candidates:
            message = f'unexpected request {method} {path}'
            raise AssertionError(message)
        status, answer = self.routes[max(candidates, key=lambda key: len(key[1]))](path, body)
        response = Response(url, {} if answer is UNREADABLE else answer, status=status)
        if status == 204:
            response.text = ''
        if answer is UNREADABLE:
            response.text = 'not json'
            response.json = self.unreadable
        return response

    @staticmethod
    def unreadable():
        message, document = 'Expecting value', 'not json'
        raise requests.exceptions.JSONDecodeError(message, document, 0)

    def on(self, method, prefix, function):
        self.routes[method, prefix] = function

    def posts(self):
        return [body for method, path, body in self.sent if (method, path) == ('POST', '/payments')]

    def count(self, method, prefix):
        return len([1 for sent_method, path, _body in self.sent if sent_method == method and path.startswith(prefix)])


class SavedCardCase(MoyasarFixture, LiwanPayerCase):
    """A live Moyasar gateway answering through a fake transport, a customer and a posted 115 SAR invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()
        cls.service = cls.env['liwan.payments.service']

    def setUp(self):
        super().setUp()
        self.gateway = FakeGateway()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        self.gateway.on('POST', '/payments/', lambda _path, _body: (200, {}))  # The void of a payment (answer not trusted).
        self.enterContext(patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=self.gateway))
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))

    def save_card(self, partner=None, provider=None, token_id=TOKEN_ID, **overrides):
        return self.env['payment.token']._liwan_save_card(
            partner or self.customer, provider or self.moyasar, gateway_token(token_id, **overrides), CONSENT,
        )

    def charge(self, document=None, token=None):
        result = self.service._liwan_charge_invoice(document or self.invoice, token)
        self.env.invalidate_all()
        return result

    def attempts(self, document=None):
        return self.env['payment.transaction'].search([
            ('operation', '=', 'offline'), ('invoice_ids', 'in', (document or self.invoice).ids),
        ], order='id')

    def fresh_invoice(self):
        return self.customer_invoice()

    def invoice_for(self, partner):
        """A posted 115 SAR customer invoice of ``partner``."""
        document = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': partner.id, 'currency_id': self.env.ref('base.SAR').id,
            'invoice_date': '2026-10-28', 'invoice_date_due': '2026-11-27',
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 115.0, 'tax_ids': []})],
        })
        document.action_post()
        return document

    def unstamp(self, attempt):
        """Forget when the gateway was last asked about ``attempt``, so the next resolve asks again."""
        attempt.liwan_gateway_checked_at = False
        self.env.flush_all()

    @staticmethod
    def raising(error):
        def route(_path, _body):
            raise error
        return route

    def open_attempt(self, document=None):
        """An attempt whose outcome is unknown: the gateway did not answer, so it stays a draft."""
        self.gateway.on('POST', '/payments', self.timeout_on_post)
        result = self.charge(document)
        self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
        return self.attempts(document)

    @staticmethod
    def timeout_on_post(_path, _body):
        raise requests.exceptions.Timeout

    def holds_payment_as(self, status):
        """The gateway holds the payment of the latest charge request in ``status`` (what a lookup by its key answers)."""
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_for(self.gateway.last_post, status)))

    def demand_authentication(self):
        """Every charge request is answered ``initiated`` with the page of a 3-D Secure demand."""
        source = {'type': 'token', 'transaction_url': PAGE, 'message': PROVIDER_SECRET}
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'initiated', source=source)))


@tagged('post_install', '-at_install', 'liwan')
class TestSavedCardToken(SavedCardCase):
    """A saved card exists only through ``_liwan_save_card``, with the payer's consent, for one customer."""

    def test_a_card_of_an_offered_gateway_cannot_be_created_without_consent(self):
        values = {
            'provider_id': self.moyasar.id, 'partner_id': self.customer.id, 'provider_ref': TOKEN_ID,
            'payment_method_id': self.card.id,
        }
        with self.assertRaisesRegex(ValidationError, 'consent'), self.env.cr.savepoint():
            self.env['payment.token'].create(values)
        self.assertTrue(self.env['payment.token'].create({**values, 'liwan_consent_at': CONSENT}))
        self.assertFalse(self.env['payment.token']._fields['liwan_consent_at'].copy)

    def test_saving_a_card_records_the_consent_and_keeps_only_the_last_four_digits(self):
        saved = self.save_card()
        self.assertEqual(
            (saved.partner_id, saved.provider_id, saved.provider_ref, saved.payment_details, saved.liwan_consent_at),
            (self.customer, self.moyasar, TOKEN_ID, '1111', CONSENT),
        )
        self.assertEqual((saved.payment_method_id, saved.active, saved.company_id), (self.card, True, self.env.company))
        self.assertEqual(self.save_card(token_id=TOKEN_ID), saved, 'a replay returns the card already kept')
        self.assertEqual(self.env['payment.token'].search_count([('provider_id', '=', self.moyasar.id)]), 1)

    def test_a_mada_card_is_kept_under_the_mada_method(self):
        mada = self.save_card(brand='mada')
        self.assertEqual(mada.payment_method_id.code, 'mada')

    def test_every_refusal_has_a_stable_reason(self):
        Token = self.env['payment.token']
        refusals = {
            'consent_required': lambda: Token._liwan_save_card(self.customer, self.moyasar, gateway_token(), None),
            'not_supported': lambda: Token._liwan_save_card(self.customer, self.paymob, gateway_token(), CONSENT),
            'invalid_card': lambda: Token._liwan_save_card(self.customer, self.moyasar, {'id': TOKEN_ID}, CONSENT),
            'not_active': lambda: self.save_card(status='initiated'),
        }
        for reason, attempt in refusals.items():
            with self.subTest(reason=reason), self.assertRaises(CardRefused) as caught:
                attempt()
            self.assertEqual(caught.exception.reason, reason)
        self.moyasar.sudo().write({'state': 'disabled'})
        with self.assertRaises(CardRefused) as caught:
            self.save_card()
        self.assertEqual(caught.exception.reason, 'provider_disabled')
        self.assertFalse(Token.search([('provider_id', '=', self.moyasar.id)]))

    def test_a_token_fetched_with_another_key_than_the_one_now_in_force_is_refused(self):
        fetched = gateway_token()
        self.moyasar.sudo().write({'moyasar_secret_key': 'sk_live_replaced_account'})
        with self.assertRaises(CardRefused) as caught:
            self.env['payment.token']._liwan_save_card(self.customer, self.moyasar, fetched, CONSENT)
        self.assertEqual(caught.exception.reason, 'provider_changed')
        self.assertFalse(self.env['payment.token'].search([('provider_id', '=', self.moyasar.id)]))
        refetched = {**fetched, 'key_fingerprint': self.moyasar._liwan_moyasar_key_fingerprint()}
        self.assertTrue(self.env['payment.token']._liwan_save_card(self.customer, self.moyasar, refetched, CONSENT))

    def test_a_gateway_token_belongs_to_one_customer(self):
        saved = self.save_card()
        stranger = self.env['res.partner'].create({'name': 'Stranger'})
        with self.assertRaises(CardRefused) as caught:
            self.save_card(partner=stranger)
        self.assertEqual(caught.exception.reason, 'other_owner')
        colleague = self.env['res.partner'].create({'name': 'Colleague', 'parent_id': self.customer.id})
        self.assertEqual(self.save_card(partner=colleague), saved, "a contact of the same customer is the customer's")
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env['payment.token'].create({
                'provider_id': self.moyasar.id, 'partner_id': stranger.id, 'provider_ref': TOKEN_ID,
                'payment_method_id': self.card.id, 'liwan_consent_at': CONSENT,
            })

    def test_the_cards_of_a_customer_are_its_own_and_its_commercial_partners_in_the_current_company(self):
        mine = self.save_card()
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.customer.id})
        second = self.save_card(partner=contact, token_id=OTHER_TOKEN_ID)
        other_customer = self.env['res.partner'].create({'name': 'Other customer'})
        self.save_card(partner=other_customer, token_id='token_other_customer')
        self.assertEqual(self.service._liwan_cards_of(contact), second | mine)
        self.assertEqual(list(self.service._liwan_cards_of(contact).ids), [second.id, mine.id], 'newest first')
        self.assertEqual(self.service._liwan_cards_of(self.customer), mine, "a contact's card is not the customer's")
        mine.active = False
        self.assertEqual(self.service._liwan_cards_of(contact), second)

    def test_only_a_gateway_that_keeps_cards_is_marked_so(self):
        self.assertTrue(self.moyasar._liwan_supports_saved_cards())
        self.assertFalse(self.paymob._liwan_supports_saved_cards())


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarTokenGateway(SavedCardCase):
    """The gateway helpers: a strict token shape, a status-aware refusal, the publishable key."""

    def fetch(self, answer, status=200):
        self.gateway.on('GET', '/tokens/', lambda _path, _body: (status, answer))
        return self.moyasar._liwan_moyasar_fetch_token(TOKEN_ID)

    def test_a_fetched_token_keeps_only_what_saving_reads(self):
        fetched = self.fetch(token_answer(metadata={'liwan_setup': 'state'}))
        self.assertEqual(fetched, gateway_token(metadata={'liwan_setup': 'state'}))
        self.assertEqual(fetched['key_fingerprint'], hashlib.sha256(LIVE_KEY.encode()).hexdigest())
        self.assertEqual(self.gateway.sent, [('GET', f'/tokens/{TOKEN_ID}', None)])
        self.assertNotIn(CARD_NAME, str(fetched))

    def test_a_token_answer_of_another_shape_is_refused(self):
        wrong = (
            [], 'text', token_answer(token_id='token_other'), {**token_answer(), 'metadata': None},
            {**token_answer(), 'last_four': '12'}, {**token_answer(), 'last_four': 1111},
            {key: value for key, value in token_answer().items() if key != 'brand'},
            {key: value for key, value in token_answer().items() if key != 'status'},
        )
        for answer in wrong:
            with self.subTest(answer=str(answer)[:60]), self.assertRaises(ValueError):
                self.fetch(answer)

    def test_a_refused_request_reports_its_status_without_the_gateway_text(self):
        for status in (404, 500):
            with self.subTest(status=status), self.assertRaises(MoyasarError) as caught:
                self.fetch({'message': PROVIDER_SECRET}, status=status)
            self.assertEqual(caught.exception.status, status)
            self.assertNotIn(PROVIDER_SECRET, str(caught.exception))
        self.gateway.on('GET', '/tokens/', self.timeout_on_post)
        with self.assertRaises(MoyasarError) as caught:
            self.moyasar._liwan_moyasar_fetch_token(TOKEN_ID)
        self.assertIsNone(caught.exception.status)

    def test_the_publishable_key_must_match_the_mode_and_is_never_required(self):
        self.assertEqual(self.moyasar._liwan_payments_missing_credentials(), [])
        self.assertTrue(self.moyasar._liwan_payments_configured())
        self.assertEqual(self.moyasar._liwan_payments_credentials_present()['moyasar_publishable_key'], False)
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.moyasar.sudo().write({
            'moyasar_secret_key': TEST_KEY, 'moyasar_publishable_key': 'pk_live_public', 'state': 'test',
        })
        with self.assertRaisesRegex(ValidationError, 'publishable key is not for this mode'):
            self.moyasar.sudo().action_check_moyasar_keys()
        self.moyasar.sudo().moyasar_publishable_key = 'pk_test_public'
        self.assertEqual(self.moyasar.sudo().action_check_moyasar_keys()['params']['type'], 'success')
        self.assertEqual(self.moyasar._liwan_payments_credentials_present()['moyasar_publishable_key'], True)


@tagged('post_install', '-at_install', 'liwan')
class TestOffSessionCharge(SavedCardCase):
    """One transaction per attempt; an unknown outcome is asked about, never sent again."""

    def test_a_paid_charge_is_recorded_on_the_invoice_and_a_second_call_is_already_paid(self):
        saved = self.save_card()
        result = self.charge()
        attempt = self.attempts()
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('paid', None, attempt.id))
        self.assertEqual(
            (attempt.state, attempt.operation, attempt.token_id, attempt.is_post_processed, attempt.amount),
            ('done', 'offline', saved, True, 115.0),
        )
        self.assertEqual(self.invoice.payment_state, 'paid')
        self.assertEqual(attempt.payment_id.payment_transaction_id, attempt)
        body = self.gateway.posts()[0]
        self.assertEqual(UUID(body['given_id']).version, 4)
        self.assertEqual(
            (body['amount'], body['currency'], body['source'], body['metadata']),
            (11500, 'SAR', {'type': 'token', 'token': TOKEN_ID, '3ds': False}, {'liwan_reference': attempt.reference}),
        )
        self.assertEqual((body['description'], attempt.liwan_given_id), (attempt.reference, body['given_id']))
        again = self.charge()
        self.assertEqual((again['state'], again['reason']), ('refused', 'already_paid'))
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(len(self.attempts()), 1)

    def test_a_charge_with_no_card_or_no_money_due_attempts_nothing(self):
        self.assertEqual(self.charge()['reason'], 'no_card')
        self.save_card()
        draft = self.customer_invoice(post=False)
        for document, reason in ((draft, 'not_payable'), (self.customer_invoice(move_type='out_refund'), 'not_payable')):
            with self.subTest(reason=reason, document=document.move_type):
                self.assertEqual(self.charge(document), {'state': 'refused', 'reason': reason, 'transaction_id': None})
        self.assertFalse(self.gateway.sent)

    def test_the_newest_active_card_is_charged_by_default(self):
        self.save_card()
        newest = self.save_card(token_id=OTHER_TOKEN_ID)
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(self.gateway.posts()[0]['source']['token'], OTHER_TOKEN_ID)
        self.assertEqual(self.attempts().token_id, newest)

    def test_a_card_of_another_customer_or_company_is_never_charged(self):
        stranger = self.env['res.partner'].create({'name': 'Stranger'})
        theirs = self.save_card(partner=stranger)
        other = self.env['res.company'].create(company_values('Saved card company B'))
        foreign_provider = self.env['payment.provider'].search([('code', '=', 'moyasar'), ('company_id', '=', other.id)])
        foreign_provider.sudo().write({**CREDENTIALS, 'state': 'enabled', 'is_published': True})
        foreign = self.save_card(provider=foreign_provider, token_id=OTHER_TOKEN_ID)
        self.assertEqual(foreign.company_id, other)
        for card in (theirs, foreign):
            with self.subTest(card=card.partner_id.name):
                self.assertEqual(self.charge(token=card)['reason'], 'token_other_owner')
        self.assertFalse(self.gateway.sent)
        self.assertFalse(self.attempts())
        self.assertEqual(self.charge()['reason'], 'no_card', "the customer has no card of its own")

    def test_a_removed_unknown_or_inactive_card_is_no_card(self):
        saved = self.save_card()
        saved.active = False
        self.assertEqual(self.charge(token=saved)['reason'], 'no_card')
        self.assertEqual(self.charge(token=self.env['payment.token'].browse(999999999))['reason'], 'no_card')
        self.assertFalse(self.gateway.posts())

    def test_a_gateway_that_keeps_no_cards_is_refused(self):
        paymob_card = self.env['payment.token'].create({
            'provider_id': self.paymob.id, 'partner_id': self.customer.id, 'provider_ref': 'paymob_ref',
            'payment_method_id': self.card.id, 'liwan_consent_at': CONSENT,
        })
        self.assertEqual(self.charge(token=paymob_card), {'state': 'refused', 'reason': 'not_supported', 'transaction_id': None})
        self.assertFalse(self.gateway.sent)
        self.assertFalse(self.attempts())

    def test_a_decline_leaves_the_invoice_open_and_a_retry_is_a_new_attempt(self):
        self.save_card()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(
            body, 'failed', source={'type': 'token', 'response_code': '51', 'message': PROVIDER_SECRET},
        )))
        first = self.charge()
        self.assertEqual((first['state'], first['reason'], first['response_code']), ('failed', 'declined', '51'))
        declined = self.attempts()
        self.assertEqual((declined.state, declined.liwan_charge_reason), ('error', 'declined'))
        self.assertNotIn(PROVIDER_SECRET, str(first) + declined.state_message)
        self.assertNotIn(self.invoice.payment_state, ('paid', 'in_payment'))
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        second = self.charge()
        self.assertEqual(second['state'], 'paid')
        attempts = self.attempts()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len(set(attempts.mapped('liwan_given_id'))), 2)
        self.assertEqual([body['given_id'] for body in self.gateway.posts()], attempts.mapped('liwan_given_id'))
        self.assertEqual(second['transaction_id'], attempts[1].id)

    def test_a_payment_that_demands_authentication_is_voided_and_ends_once_the_gateway_confirms(self):
        self.save_card()
        self.demand_authentication()
        self.holds_payment_as('voided')
        with captured_logs(*LOGGERS) as lines:
            result = self.charge()
        self.assertEqual((result['state'], result['reason']), ('failed', 'authentication_required'))
        attempt = self.attempts()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'authentication_required'))
        self.assertEqual(self.gateway.count('POST', '/payments/'), 1, 'the payment is voided at the gateway')
        self.assertTrue(self.gateway.sent[-2][1].endswith(f'/{attempt.liwan_given_id}/void'))
        self.assertEqual(self.gateway.sent[-1][:2], ('GET', f'/payments/{attempt.liwan_given_id}'), 'then asked about')
        self.assertNotIn(PAGE, str(result) + str(attempt.state_message) + '\n'.join(lines))
        self.assertNotIn(self.invoice.payment_state, ('paid', 'in_payment'))
        # The attempt is final: it blocks neither the payer's hosted checkout nor another charge.
        now = fields.Datetime.now()
        self.assertFalse(checkout_open(attempt, now - OPEN_CHECKOUT))
        self.assertFalse(charge_unresolved(attempt, now - UNRESOLVED_CHARGE))
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(len(self.attempts()), 2)

    def test_a_payment_that_demands_authentication_stays_open_until_the_gateway_confirms_it_final(self):
        self.save_card()
        self.demand_authentication()
        self.gateway.on('POST', '/payments/', lambda _path, _body: (500, {'message': PROVIDER_SECRET}))
        self.holds_payment_as('initiated')
        with captured_logs(*LOGGERS) as lines:
            first = self.charge()
        self.assertEqual((first['state'], first['reason']), ('failed', 'authentication_required'))
        attempt = self.attempts()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', 'authentication_required'))
        self.assertNotIn(PAGE, str(first) + '\n'.join(lines))
        again = self.charge()
        self.assertEqual((again['state'], again['reason'], again['transaction_id']), ('in_progress', 'in_progress', attempt.id))
        with self.assertRaises(CheckoutOpen):
            self.env['liwan.payments.payer']._liwan_start(self.invoice, self.moyasar.id, self.card.id)
        self.age(attempt, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual(attempt.state, 'draft', 'still initiated: the void is tried again and nothing ends')
        self.assertEqual(self.gateway.count('POST', '/payments/'), 2)
        self.gateway.on('POST', '/payments/', lambda _path, _body: (200, {}))
        self.holds_payment_as('voided')
        self.unstamp(attempt)
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'authentication_required'))
        self.gateway.sent.clear()
        self.service._liwan_cron_resolve_card_charges()
        self.assertFalse(self.gateway.sent, 'a void confirmed late is asked about at most once an hour, like any other')
        attempt.liwan_gateway_checked_at = fields.Datetime.now() - ENDED_RESOLVE_EVERY - timedelta(minutes=1)
        self.env.flush_all()
        self.service._liwan_cron_resolve_card_charges()
        self.assertEqual(self.gateway.count('GET', '/payments/'), 1, 'it stays in the 30-day watch for a late capture')
        self.assertFalse(self.gateway.posts(), 'nothing was charged while the first attempt was being confirmed')
        self.assertEqual(self.charge()['transaction_id'], self.attempts()[-1].id)
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(len(self.attempts()), 2, 'a new attempt starts only after the first is confirmed final')

    def test_a_payment_that_stays_initiated_without_a_demand_is_never_voided_or_charged_again(self):
        self.save_card()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'initiated')))
        first = self.charge()
        self.assertEqual((first['state'], first['reason']), ('in_progress', 'in_progress'))
        attempt = self.attempts()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.holds_payment_as('initiated')
        self.assertEqual(self.charge()['reason'], 'in_progress')
        self.assertEqual(self.gateway.count('GET', '/payments/'), 0, 'a young attempt is not asked about')
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        for age in (FRESH_ATTEMPT, UNRESOLVED_CHARGE + timedelta(days=3)):
            self.age(attempt, age)
            self.unstamp(attempt)
            result = self.charge()
            self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('in_progress', 'in_progress', attempt.id))
            self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.assertEqual(self.gateway.count('GET', '/payments/'), 2)
        self.assertEqual(self.gateway.count('POST', '/payments/'), 0, 'no demand for authentication: nothing to void')
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(len(self.attempts()), 1)

    def test_a_payment_paid_after_an_open_initiated_answer_is_recorded_once(self):
        self.save_card()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'initiated')))
        self.assertEqual(self.charge()['reason'], 'in_progress')
        attempt = self.attempts()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_of(attempt, 'paid')))
        result = self.charge()
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('paid', None, attempt.id))
        self.assertEqual((attempt.state, attempt.is_post_processed, attempt.liwan_charge_reason), ('done', True, False))
        self.assertEqual(self.invoice.payment_state, 'paid')
        self.assertEqual(self.charge()['reason'], 'already_paid')
        self.service._liwan_cron_resolve_card_charges()
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]), 1)
        self.assertEqual(len(self.attempts()), 1)
        self.assertEqual(len(self.gateway.posts()), 1)

    def test_a_payment_that_fails_after_an_initiated_answer_ends_and_a_retry_is_a_new_attempt(self):
        self.save_card()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'initiated')))
        self.charge()
        attempt = self.attempts()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        for status, reason in (('failed', 'declined'), ('voided', 'gateway_refused')):
            with self.subTest(status=status):
                self.gateway.on('GET', '/payments/', lambda _path, _body, status=status: (200, payment_of(attempt, status)))
                self.assertEqual(self.charge()['reason'], reason)
                self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', reason))
                self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'initiated')))
                retry = self.charge()
                self.assertEqual(retry['reason'], 'in_progress')
                self.assertNotEqual(retry['transaction_id'], attempt.id)
                attempt = self.attempts()[-1]
                self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))

    def test_a_capture_that_arrives_after_an_attempt_ended_for_authentication_is_recorded_and_flagged(self):
        self.save_card()
        self.demand_authentication()
        self.holds_payment_as('voided')
        self.assertEqual(self.charge()['reason'], 'authentication_required')
        attempt = self.attempts()
        self.assertEqual(attempt.state, 'error')
        self.gateway.sent.clear()
        self.service._liwan_cron_resolve_card_charges()
        self.assertFalse(self.gateway.sent, 'asked about at most once an hour')
        attempt.liwan_gateway_checked_at = fields.Datetime.now() - ENDED_RESOLVE_EVERY - timedelta(minutes=1)
        self.env.flush_all()
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual(self.gateway.count('GET', '/payments/'), 1)
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'authentication_required'), 'still voided')
        self.holds_payment_as('paid')
        attempt.liwan_gateway_checked_at = fields.Datetime.now() - ENDED_RESOLVE_EVERY - timedelta(minutes=1)
        self.env.flush_all()
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason, attempt.is_post_processed), ('done', 'paid_after_ended', True))
        self.assertEqual(self.invoice.payment_state, 'paid')
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]), 1)
        self.service._liwan_cron_resolve_card_charges()
        self.assertEqual(self.charge()['reason'], 'already_paid')

    def test_the_cron_stops_asking_about_an_attempt_ended_for_authentication_after_thirty_days(self):
        self.save_card()
        self.demand_authentication()
        self.holds_payment_as('voided')
        self.charge()
        attempt = self.attempts()
        self.age(attempt, ENDED_RESOLVE_FOR + timedelta(days=1))
        self.unstamp(attempt)
        self.gateway.sent.clear()
        self.service._liwan_cron_resolve_card_charges()
        self.assertFalse(self.gateway.sent)

    def test_a_gateway_refusal_ends_the_attempt_and_a_server_error_leaves_it_open(self):
        self.save_card()
        refused = self.fresh_invoice()
        self.gateway.on('POST', '/payments', lambda _path, _body: (400, {'message': PROVIDER_SECRET}))
        self.assertEqual(self.charge(refused)['reason'], 'gateway_refused')
        self.assertEqual(self.attempts(refused).liwan_charge_reason, 'gateway_refused')
        for kind, route in (
            ('5xx', lambda _path, _body: (502, {'message': PROVIDER_SECRET})),
            ('timeout', self.timeout_on_post),
            ('unreadable', lambda _path, _body: (200, '')),
        ):
            with self.subTest(kind=kind):
                document = self.fresh_invoice()
                self.gateway.on('POST', '/payments', route)
                result = self.charge(document)
                self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
                self.assertEqual(self.attempts(document).state, 'draft')

    def test_an_answer_that_is_not_this_attempts_payment_settles_nothing(self):
        self.save_card()
        mismatches = {
            'other id': {'id': str(uuid4())}, 'other amount': {'amount': 100}, 'other currency': {'currency': 'USD'},
            'other reference': {'metadata': {'liwan_reference': 'someone-else'}},
            'on an invoice': {'invoice_id': 'a-hosted-invoice'},
        }
        for label, change in mismatches.items():
            with self.subTest(label), mute_logger('odoo.addons.liwan_payments.models.payment_transaction_moyasar'):
                document = self.fresh_invoice()
                self.gateway.on('POST', '/payments', lambda _path, body, change=change: (201, payment_for(body, **change)))
                result = self.charge(document)
                self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
                self.assertEqual(self.attempts(document).state, 'draft')
                self.assertNotIn(document.payment_state, ('paid', 'in_payment'))

    def test_an_unknown_outcome_is_never_sent_again(self):
        self.save_card()
        attempt = self.open_attempt()
        for _call in range(2):
            again = self.charge()
            self.assertEqual((again['state'], again['reason'], again['transaction_id']), ('in_progress', 'in_progress', attempt.id))
        self.assertEqual(len(self.gateway.posts()), 1, 'a draft younger than the window is not even asked about')
        self.assertEqual(self.gateway.count('GET', '/payments/'), 0)
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda path, _body: (
            (200, payment_of(attempt)) if path.endswith(attempt.liwan_given_id) else (404, {})
        ))
        found = self.charge()
        self.assertEqual((found['state'], found['transaction_id']), ('paid', attempt.id))
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual((attempt.state, attempt.is_post_processed, self.invoice.payment_state), ('done', True, 'paid'))
        self.assertEqual(len(self.attempts()), 1)

    def test_an_older_attempt_the_gateway_does_not_know_is_sent_again_with_the_same_key(self):
        self.save_card()
        attempt = self.open_attempt()
        first = self.gateway.posts()[0]
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {'message': PROVIDER_SECRET}))
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        result = self.charge()
        self.assertEqual((result['state'], result['transaction_id']), ('paid', attempt.id))
        self.assertEqual(len(self.gateway.posts()), 2)
        self.assertEqual(self.gateway.posts()[1], first, 'the identical request: same key, amount, currency and card')
        self.assertEqual((attempt.state, attempt.is_post_processed), ('done', True))
        self.assertEqual(len(self.attempts()), 1)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]), 1)

    def test_the_original_that_landed_late_is_settled_once_by_the_gateways_first_answer(self):
        self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        landed = []
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404 if not landed else 200, {}))
        self.gateway.on('POST', '/payments', lambda _path, body: (landed.append(body) or 201, payment_for(body)))
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(self.charge()['reason'], 'already_paid')
        self.service._liwan_cron_resolve_card_charges()
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]), 1)
        self.assertEqual({body['given_id'] for body in self.gateway.posts()}, {attempt.liwan_given_id})

    def test_an_older_attempt_whose_card_is_gone_is_not_sent_again(self):
        saved = self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        saved._liwan_remove()
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.assertEqual(self.charge()['reason'], 'no_card', 'no card, nothing attempted; the cron settles the old one')
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'not_resent'))
        self.assertEqual(len(self.gateway.posts()), 1)
        result = self.service._liwan_charge_resolve(attempt.id)
        self.assertEqual((result['state'], result['reason']), ('failed', 'not_resent'))

    def test_a_resend_the_gateway_refuses_is_confirmed_by_the_key_before_it_ends_the_attempt(self):
        self.save_card()
        answers = {'found': None, 'unknown': 500, 'none': 404}
        for label, status in answers.items():
            with self.subTest(label):
                document = self.fresh_invoice()
                attempt = self.open_attempt(document)
                self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
                asked = []

                def route(_path, _body, status=status, attempt=attempt, asked=asked):
                    asked.append(1)
                    if len(asked) == 1 or status == 404:
                        return 404, {}
                    return (200, payment_of(attempt)) if status is None else (status, {})
                self.gateway.on('GET', '/payments/', route)
                self.gateway.on('POST', '/payments', lambda _path, _body: (400, {'message': PROVIDER_SECRET}))
                result = self.charge(document)
                self.assertEqual(len(asked), 2, 'the refused resend is confirmed by asking by the key')
                if label == 'found':
                    self.assertEqual((result['state'], attempt.state), ('paid', 'done'))
                elif label == 'unknown':
                    self.assertEqual((result['state'], result['reason'], attempt.state), ('unknown', 'unreachable', 'draft'))
                else:
                    self.assertEqual((result['reason'], attempt.liwan_charge_reason), ('gateway_refused', 'gateway_refused'))
                self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))

    def assert_not_resent(self, change, partner=None):
        """An open attempt the gateway does not know, after ``change(document, attempt)``: ended, nothing sent."""
        self.save_card(partner)
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        document = self.invoice_for(partner) if partner else self.fresh_invoice()
        attempt = self.open_attempt(document)
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        change(document, attempt)
        self.env.flush_all()
        result = self.service._liwan_charge_resolve(attempt.id)
        self.assertEqual((result['state'], result['reason']), ('failed', 'not_resent'))
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'not_resent'))
        self.assertEqual(len(self.gateway.posts()), 1, 'nothing was sent again')

    def test_an_open_attempt_is_not_resent_after_the_contact_moved(self):
        old, new = self.env['res.partner'].create([{'name': name, 'is_company': True} for name in ('Old', 'New')])
        contact = self.env['res.partner'].create({'name': 'Moving contact', 'parent_id': old.id})
        self.assert_not_resent(lambda _document, _attempt: contact.write({'parent_id': new.id}), contact)

    def test_a_resend_is_refused_when_the_invoice_was_paid_meanwhile(self):
        self.assert_not_resent(lambda document, _attempt: self.patch(type(document), '_liwan_pay_state', lambda _move: 'paid'))

    def test_a_resend_is_refused_when_the_amount_due_changed_meanwhile(self):
        self.assert_not_resent(lambda document, _attempt: self.patch(type(document), '_liwan_pay_amount', lambda _move: 100.0))

    def test_a_resend_is_refused_when_a_hosted_checkout_opened_meanwhile(self):
        self.assert_not_resent(
            lambda document, _attempt: self.moyasar_transaction(invoice_ids=[Command.set(document.ids)]),
        )

    def test_a_resend_is_refused_when_the_attempt_is_older_than_a_day(self):
        self.assert_not_resent(lambda _document, attempt: self.age(attempt, UNRESOLVED_CHARGE + timedelta(minutes=1)))

    def test_a_resend_is_refused_when_the_card_was_archived_meanwhile(self):
        self.assert_not_resent(lambda _document, _attempt: self.env['payment.token'].search([]).write({'active': False}))

    def test_a_resend_is_refused_when_the_card_belongs_to_another_customer_now(self):
        def move_card(_document, attempt):
            attempt.token_id.partner_id = self.env['res.partner'].create({'name': 'New owner'})
        self.assert_not_resent(move_card)

    def test_two_resolves_of_one_attempt_ask_the_gateway_once(self):
        self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        nested = []
        seen = []

        def route(_path, _body):
            self.env.invalidate_all()
            seen.append(bool(attempt.liwan_gateway_checked_at))
            nested.append(self.service._liwan_charge_resolve(attempt.id))
            return 200, payment_of(attempt)
        self.gateway.on('GET', '/payments/', route)
        result = self.service._liwan_charge_resolve(attempt.id)
        self.assertEqual(result['state'], 'paid')
        self.assertEqual(seen, [True], 'the ask is stamped before the request is sent')
        self.assertEqual((nested[0]['state'], nested[0]['reason']), ('in_progress', 'in_progress'))
        self.assertEqual(self.gateway.count('GET', '/payments/'), 1)
        again = self.service._liwan_charge_resolve(attempt.id)
        self.assertEqual(again['state'], 'paid')
        self.assertEqual(self.gateway.count('GET', '/payments/'), 1)

    def test_an_older_attempt_that_cannot_be_asked_about_blocks_a_new_charge(self):
        self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        for status in (500, 401):
            self.unstamp(attempt)
            self.gateway.on('GET', '/payments/', lambda _path, _body, status=status: (status, {}))
            result = self.charge()
            self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('unknown', 'unreachable', attempt.id))
        self.unstamp(attempt)
        self.gateway.on('GET', '/payments/', self.timeout_on_post)
        self.assertEqual(self.charge()['state'], 'unknown')
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(len(self.attempts()), 1)
        self.assertEqual(attempt.state, 'draft')

    def test_an_older_attempt_found_declined_is_reported_and_a_retry_is_a_new_attempt(self):
        self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_of(
            attempt, 'failed', source={'response_code': '05'},
        )))
        result = self.charge()
        self.assertEqual((result['state'], result['reason'], result['response_code']), ('failed', 'declined', '05'))
        self.assertEqual(len(self.gateway.posts()), 1)
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(len(self.attempts()), 2)

    def test_an_older_attempt_of_another_card_than_the_one_named_is_left_alone(self):
        first = self.save_card()
        attempt = self.open_attempt()
        self.assertEqual(attempt.token_id, first)
        second = self.save_card(token_id=OTHER_TOKEN_ID)
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        result = self.charge(token=second)
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('in_progress', 'in_progress', attempt.id))
        self.assertFalse(self.gateway.count('GET', '/payments/'), 'not even asked about for another card')
        self.assertEqual(len(self.gateway.posts()), 1)
        sent = self.charge(token=first)
        self.assertEqual((sent['state'], sent['transaction_id']), ('paid', attempt.id))
        self.assertEqual([body['source']['token'] for body in self.gateway.posts()], [TOKEN_ID, TOKEN_ID])

    def test_the_cron_settles_old_open_attempts_and_leaves_young_ones(self):
        self.save_card()
        old = self.open_attempt()
        young = self.open_attempt(self.fresh_invoice())
        gone = self.open_attempt(self.fresh_invoice())
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        self.age(old, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.age(gone, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.gateway.sent.clear()

        def answer(path, _body):
            return (200, payment_of(old)) if path.endswith(old.liwan_given_id) else (404, {})
        self.gateway.on('GET', '/payments/', answer)
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual((old.state, old.is_post_processed), ('done', True))
        self.assertEqual((gone.state, gone.is_post_processed), ('done', True), 'sent again with its own key')
        self.assertEqual(young.state, 'draft')
        self.assertEqual(self.gateway.count('GET', '/payments/'), 2)
        self.assertEqual([body['given_id'] for body in self.gateway.posts()], [gone.liwan_given_id])
        self.service._liwan_cron_resolve_card_charges()
        self.assertEqual(self.gateway.count('GET', '/payments/'), 2, 'a settled attempt is not asked about again')
        self.assertTrue(self.env.ref('liwan_payments.ir_cron_resolve_card_charges').active)

    def test_an_open_hosted_checkout_of_the_invoice_blocks_the_charge(self):
        self.save_card()
        for label, make in (
            ('moyasar', lambda link: self.moyasar_transaction(**link)),
            ('paymob', lambda link: self.paymob_transaction(115.0, **link)),
        ):
            with self.subTest(label):
                document = self.fresh_invoice()
                hosted = make({'invoice_ids': [Command.set(document.ids)]})
                result = self.charge(document)
                self.assertEqual((result['state'], result['reason']), ('in_progress', 'in_progress'))
                self.assertFalse(self.gateway.posts())
                self.assertFalse(self.attempts(document))
                self.age(hosted, timedelta(hours=3))
                self.assertEqual(self.charge(document)['state'], 'paid', 'an old unanswered checkout no longer blocks')
                self.gateway.sent.clear()

    def test_an_unresolved_off_session_attempt_blocks_the_hosted_checkout(self):
        self.save_card()
        attempt = self.open_attempt()
        with self.assertRaises(CheckoutOpen):
            self.env['liwan.payments.payer']._liwan_start(self.invoice, self.moyasar.id, self.card.id)
        now = fields.Datetime.now()
        self.assertTrue(charge_unresolved(attempt, now - UNRESOLVED_CHARGE))
        self.age(attempt, UNRESOLVED_CHARGE + timedelta(minutes=1))
        self.assertFalse(charge_unresolved(attempt, now - UNRESOLVED_CHARGE))
        attempt.state = 'error'
        self.assertFalse(charge_unresolved(attempt, now - timedelta(days=30)))

    def test_only_the_invoices_partner_or_its_commercial_partner_owns_a_card_for_it(self):
        company = self.env['res.partner'].create({'name': 'Company C', 'is_company': True})
        x = self.env['res.partner'].create({'name': 'X', 'parent_id': company.id})
        y = self.env['res.partner'].create({'name': 'Y', 'parent_id': company.id})
        card_x = self.save_card(partner=x)
        invoice_y, invoice_c = self.invoice_for(y), self.invoice_for(company)
        self.assertEqual(self.charge(invoice_y, card_x)['reason'], 'token_other_owner')
        self.assertEqual(self.charge(invoice_y)['reason'], 'no_card')
        self.assertEqual(self.charge(invoice_c, card_x)['reason'], 'token_other_owner')
        self.assertFalse(self.gateway.sent)
        card_company = self.save_card(partner=company, token_id=OTHER_TOKEN_ID)
        self.assertEqual(self.charge(invoice_y)['state'], 'paid', "the invoice partner's commercial partner owns it")
        self.assertEqual(self.gateway.posts()[0]['source']['token'], OTHER_TOKEN_ID)
        self.assertEqual(self.attempts(invoice_y).token_id, card_company)

    def test_a_charge_takes_only_a_card_of_the_customer_the_invoice_is_booked_on(self):
        old, new = self.env['res.partner'].create([{'name': name, 'is_company': True} for name in ('Old', 'New')])
        contact = self.env['res.partner'].create({'name': 'Moving contact', 'parent_id': old.id})
        contacts_card = self.save_card(partner=contact)
        paid, document = self.invoice_for(contact), self.invoice_for(contact)
        self.assertEqual(self.charge(paid, contacts_card)['state'], 'paid', 'the contact still belongs to the customer')
        self.gateway.sent.clear()
        contact.parent_id = new
        new_card = self.save_card(partner=new, token_id=OTHER_TOKEN_ID)
        self.assertEqual(self.charge(document)['reason'], 'no_card')
        for card in (contacts_card, new_card):
            self.assertEqual(self.charge(document, card)['reason'], 'token_other_owner')
        self.assertFalse(self.gateway.sent)
        old_card = self.save_card(partner=old, token_id='token_old_customer')
        self.assertEqual(self.charge(document)['state'], 'paid')
        self.assertEqual(self.attempts(document).token_id, old_card)

    def test_a_card_of_a_contact_later_moved_under_a_company_is_not_the_companys(self):
        loner = self.env['res.partner'].create({'name': 'Loner'})
        card = self.save_card(partner=loner)
        company = self.env['res.partner'].create({'name': 'Company D', 'is_company': True})
        loner.parent_id = company
        document = self.invoice_for(company)
        self.assertEqual(self.charge(document, card)['reason'], 'token_other_owner')
        self.assertEqual(self.charge(document)['reason'], 'no_card')
        self.assertFalse(self.service._liwan_cards_of(company))
        self.assertFalse(self.gateway.sent)

    def test_a_transport_failure_of_any_kind_or_a_retryable_status_is_an_unknown_outcome(self):
        self.save_card()
        failures = {
            'chunked': self.raising(requests.exceptions.ChunkedEncodingError()),
            'redirects': self.raising(requests.exceptions.TooManyRedirects()),
            'invalid url': self.raising(requests.exceptions.InvalidURL()),
            '408': lambda _path, _body: (408, {}),
            '409': lambda _path, _body: (409, {}),
            '425': lambda _path, _body: (425, {}),
            '429': lambda _path, _body: (429, {}),
        }
        for label, route in failures.items():
            with self.subTest(label):
                document = self.fresh_invoice()
                self.gateway.on('POST', '/payments', route)
                result = self.charge(document)
                self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
                self.assertEqual(self.attempts(document).state, 'draft')
        with self.assertRaises(MoyasarError) as caught:
            self.gateway.on('GET', '/tokens/', failures['chunked'])
            self.moyasar._liwan_moyasar_fetch_token(TOKEN_ID)
        self.assertIsNone(caught.exception.status)

    def test_a_hosted_checkout_declined_a_minute_ago_still_blocks_the_charge(self):
        self.save_card()
        for label, make in (
            ('moyasar', lambda link: self.moyasar_transaction(**link)),
            ('paymob', lambda link: self.paymob_transaction(115.0, **link)),
        ):
            for state in ('error', 'draft'):
                with self.subTest(label=label, state=state):
                    document = self.fresh_invoice()
                    hosted = make({'invoice_ids': [Command.set(document.ids)]})
                    hosted.state = state
                    self.age(hosted, minutes=1)
                    self.assertEqual(self.charge(document)['reason'], 'in_progress')
                    self.assertFalse(self.gateway.posts())
                    self.age(hosted, minutes=16 if state == 'error' else 180)
                    self.assertEqual(self.charge(document)['state'], 'paid', 'after the window it no longer blocks')
                    self.gateway.sent.clear()

    def test_a_payment_received_but_not_yet_recorded_is_in_progress_until_it_is_recorded(self):
        self.save_card()
        recording = type(self.env['payment.transaction'])._post_process

        def failing(_transactions):
            message = 'recording failed'
            raise ValidationError(message)
        self.patch(type(self.env['payment.transaction']), '_post_process', failing)
        with mute_logger('odoo.addons.liwan_payments.models.payment_transaction'):
            result = self.charge()
        attempt = self.attempts()
        self.assertEqual((attempt.state, attempt.is_post_processed), ('done', False))
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('in_progress', 'in_progress', attempt.id))
        self.assertEqual(self.charge()['reason'], 'in_progress')
        self.assertEqual(len(self.gateway.posts()), 1)
        self.patch(type(self.env['payment.transaction']), '_post_process', recording)
        attempt._post_process()  # What the stock post-processing cron does for every received, unrecorded payment.
        self.env.invalidate_all()
        self.assertEqual((attempt.is_post_processed, self.invoice.payment_state), (True, 'paid'))
        self.assertEqual(self.charge()['reason'], 'already_paid')

    def test_an_unreadable_successful_answer_is_an_unknown_outcome_never_a_failure(self):
        self.save_card()
        document = self.fresh_invoice()
        self.gateway.on('POST', '/payments', lambda _path, _body: (200, UNREADABLE))
        result = self.charge(document)
        self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
        attempt = self.attempts(document)
        self.assertEqual(attempt.state, 'draft')
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, UNREADABLE))
        self.assertEqual(self.charge(document)['state'], 'unknown')
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(attempt.state, 'draft')

    def test_no_log_line_holds_a_token_a_given_id_a_key_or_gateway_text(self):
        self.save_card()
        with captured_logs(*LOGGERS) as lines:
            self.assertEqual(self.charge()['state'], 'paid')
            self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
            self.assertEqual(self.charge(self.fresh_invoice())['reason'], 'declined')
            self.gateway.on('POST', '/payments', lambda _path, _body: (502, {'message': PROVIDER_SECRET}))
            document = self.fresh_invoice()
            self.assertEqual(self.charge(document)['state'], 'unknown')
            self.age(self.attempts(document), FRESH_ATTEMPT + timedelta(seconds=1))
            self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {'message': PROVIDER_SECRET}))
            self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
            self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
            self.charge(document)
            self.env['payment.token'].search([('provider_id', '=', self.moyasar.id)])._liwan_remove()
        given_ids = self.env['payment.transaction'].search([('operation', '=', 'offline')]).mapped('liwan_given_id')
        self.assertEqual(len(given_ids), 3)
        text = '\n'.join(lines)
        self.assertTrue(lines, 'the provider logs its own safe lines')
        for secret in (TOKEN_ID, *given_ids, LIVE_KEY, WEBHOOK_SECRET, PROVIDER_SECRET, CARD_NAME, CARD_NUMBER):
            self.assertNotIn(secret, text)

    def test_a_charge_key_is_used_once(self):
        self.save_card()
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        self.charge()
        self.charge()
        first, second = self.attempts()
        self.assertNotEqual(first.liwan_given_id, second.liwan_given_id)
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            second.liwan_given_id = first.liwan_given_id
            self.env.flush_all()

    def test_a_card_is_charged_the_same_in_both_commercial_modes(self):
        self.save_card()
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_commercial_mode(mode)
                result = self.charge(self.fresh_invoice())
                self.assertEqual((result['state'], result['reason']), ('paid', None))
                self.assertEqual(len(self.service._liwan_cards_of(self.customer)), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestCardRemoval(SavedCardCase):
    """A card is deleted at the gateway first; the gateway's refusal keeps it here."""

    def test_removal_deletes_at_the_gateway_then_archives_a_card_that_was_charged(self):
        saved = self.save_card()
        self.assertEqual(self.charge()['state'], 'paid')
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        saved._liwan_remove()
        self.assertEqual(self.gateway.sent[-1], ('DELETE', f'/tokens/{TOKEN_ID}', None))
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 1)
        self.assertEqual((saved.active, saved.provider_ref), (False, f'removed:{saved.id}'))
        self.assertTrue(saved.transaction_ids, 'the row stays for the audit of its past charge')
        self.assertFalse(self.service._liwan_cards_of(self.customer))
        later = self.fresh_invoice()
        self.assertEqual(self.charge(later)['reason'], 'no_card')
        self.assertEqual(len(self.gateway.posts()), 1)

    def test_a_card_is_never_deleted_and_an_unknown_gateway_token_counts_as_deleted(self):
        saved = self.save_card()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (404, {'message': PROVIDER_SECRET}))
        saved._liwan_remove()
        self.assertEqual(
            (saved.exists().active, saved.provider_ref, saved.payment_details), (False, f'removed:{saved.id}', False),
        )
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 1)

    def test_a_gateway_failure_keeps_the_card_active_and_chargeable(self):
        saved = self.save_card()
        for route in (
            lambda _path, _body: (500, {'message': PROVIDER_SECRET}),
            lambda _path, _body: (401, {}),
            self.timeout_on_post,
        ):
            self.gateway.on('DELETE', '/tokens/', route)
            with self.assertRaises(CardRemovalFailed) as caught:
                saved._liwan_remove()
            self.assertNotIn(PROVIDER_SECRET, str(caught.exception))
            self.assertEqual((saved.exists().active, saved.provider_ref), (True, TOKEN_ID))
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(self.gateway.posts()[0]['source']['token'], TOKEN_ID)

    def test_switching_a_gateway_away_from_live_removes_its_cards_at_the_gateway_first(self):
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        for state, first, second in (('test', TOKEN_ID, OTHER_TOKEN_ID), ('disabled', 'token_c', 'token_d')):
            with self.subTest(state=state):
                self.moyasar.sudo().write({'state': 'enabled'})
                cards = self.save_card(token_id=first) | self.save_card(token_id=second)
                self.gateway.sent.clear()
                self.moyasar.sudo().write({'state': state})
                self.assertEqual(
                    sorted(path for method, path, _body in self.gateway.sent if method == 'DELETE'),
                    sorted(f'/tokens/{ref}' for ref in (first, second)),
                )
                self.assertEqual(cards.mapped('active'), [False, False])
                self.assertEqual(set(cards.mapped('provider_ref')), {f'removed:{card.id}' for card in cards})
                self.assertEqual(self.moyasar.state, state)

    def test_a_gateway_that_cannot_delete_a_card_keeps_the_mode_and_the_cards(self):
        cards = self.save_card() | self.save_card(token_id=OTHER_TOKEN_ID)
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {'message': PROVIDER_SECRET}))
        with self.assertRaises(CardRemovalFailed), self.env.cr.savepoint():
            self.moyasar.sudo().write({'state': 'test'})
        self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True, True]))
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.login_admin()
        response = self.api('PATCH', f'/api/v1/payments/providers/{self.moyasar.id}', json={
            'state': 'test', 'credentials': {'moyasar_secret_key': 'sk_test_new'}, 'remove_cards': True,
        })
        self.assertEqual((response.status_code, response.json()['code']), (422, 'cards_not_removed'))
        self.assertNotIn(PROVIDER_SECRET, response.text)
        self.env.invalidate_all()
        self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True, True]))

    def test_archiving_a_card_by_a_plain_write_deletes_it_at_the_gateway_first(self):
        saved = self.save_card()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {'message': PROVIDER_SECRET}))
        with self.assertRaises(CardRemovalFailed), self.env.cr.savepoint():
            saved.write({'active': False})
        self.assertTrue(saved.active, 'a gateway failure keeps the card')
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        saved.write({'active': False})
        self.assertEqual(self.gateway.sent[-1], ('DELETE', f'/tokens/{TOKEN_ID}', None))
        self.assertFalse(saved.active)

    def test_deactivating_the_cards_payment_method_deletes_it_at_the_gateway_first(self):
        saved = self.save_card()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {}))
        with self.assertRaises(CardRemovalFailed), self.env.cr.savepoint():
            saved.payment_method_id.sudo().write({'active': False})
        self.assertTrue(saved.active)

    def test_the_privacy_erase_write_deletes_the_card_at_the_gateway_first(self):
        saved = self.save_card()
        erase = {'active': False, 'payment_details': False, 'provider_ref': f'erased-{saved.id}'}
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {}))
        with self.assertRaises(CardRemovalFailed), self.env.cr.savepoint():
            saved.write(erase)
        self.assertEqual((saved.active, saved.provider_ref), (True, TOKEN_ID))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        saved.write(erase)
        self.assertEqual(self.gateway.sent[-1], ('DELETE', f'/tokens/{TOKEN_ID}', None))
        self.assertEqual((saved.active, saved.provider_ref), (False, f'erased-{saved.id}'))

    def test_a_card_of_a_gateway_that_keeps_none_is_not_removed_locally(self):
        stock = self.env['payment.token'].create({
            'provider_id': self.paymob.id, 'partner_id': self.customer.id, 'provider_ref': 'paymob_ref',
            'payment_method_id': self.card.id, 'liwan_consent_at': CONSENT,
        })
        with self.assertRaises(CardRemovalFailed):
            stock._liwan_remove()
        self.assertTrue(stock.active)
        self.assertFalse(self.gateway.sent)


@tagged('post_install', '-at_install', 'liwan')
class TestProviderChangeWithCards(SavedCardCase):
    """A mode or key change that would strand saved cards is refused, or removes them first with the old key."""

    def patch_provider(self, **body):
        self.login_admin()
        response = self.api('PATCH', f'/api/v1/payments/providers/{self.moyasar.id}', json=body)
        self.env.invalidate_all()
        return response

    def cards(self, count=2):
        return self.env['payment.token'].concat(*(self.save_card(token_id=f'token_{index}') for index in range(count)))

    def test_a_change_that_would_strand_cards_is_refused_without_remove_cards(self):
        cards = self.cards()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        changes = (
            {'state': 'test'}, {'state': 'disabled'}, {'credentials': {'moyasar_secret_key': 'sk_live_replacement'}},
        )
        for change in changes:
            with self.subTest(change=sorted(change)):
                response = self.patch_provider(**change)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'cards_exist'))
                self.assertEqual(response.json()['details'], {'count': 2})
                self.assertFalse(self.gateway.count('DELETE', '/tokens/'))
                self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True, True]))
        ok = self.patch_provider(credentials={'moyasar_publishable_key': 'pk_live_public'})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(cards.mapped('active'), [True, True])
        self.assertEqual(self.patch_provider(remove_cards='yes').status_code, 422)
        self.assertEqual(self.patch_provider(remove_cards=True).json()['code'], 'invalid')

    def test_a_key_of_the_wrong_mode_removes_nothing(self):
        cards = self.cards()
        for body in (
            {'state': 'test'},
            {'state': 'test', 'credentials': {'moyasar_secret_key': 'sk_live_not_for_test'}},
            {'state': 'test', 'credentials': {'moyasar_secret_key': 'sk_test_ok', 'moyasar_publishable_key': 'pk_live_x'}},
        ):
            with self.subTest(body=sorted(body)):
                response = self.patch_provider(**body, remove_cards=True)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
                self.assertFalse(self.gateway.count('DELETE', '/tokens/'))
                self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True, True]))

    def test_more_cards_than_a_batch_are_removed_fifty_at_a_time_with_the_old_key(self):
        cards = self.cards(60)
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        values = {'moyasar_secret_key': 'sk_test_new'}
        provider = self.moyasar.with_user(self.admin)
        self.assertEqual(provider._liwan_payments_release_cards(values, 'test', remove=False)[:2], (60, 60))
        self.assertFalse(self.gateway.sent, 'without remove_cards nothing is removed')
        self.assertEqual(provider._liwan_payments_release_cards(values, 'test', remove=True)[:2], (60, 10))
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 50)
        self.env.invalidate_all()
        self.assertEqual(len(cards.filtered('active')), 10)
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY, 'no key is written by the removal')
        self.assertEqual(provider._liwan_payments_release_cards(values, 'test', remove=True)[:2], (10, 0))
        self.env.invalidate_all()
        self.assertEqual((self.gateway.count('DELETE', '/tokens/'), len(cards.filtered('active'))), (60, 0))
        used = {auth for auth, (method, _path, _body) in zip(self.gateway.auths, self.gateway.sent, strict=True) if method == 'DELETE'}
        self.assertEqual(used, {(LIVE_KEY, '')})

    def test_the_cards_are_removed_with_the_old_key_when_a_new_key_and_mode_come_together(self):
        cards = self.cards()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_new'}, remove_cards=True)
        self.assertEqual(response.status_code, 200, response.text)
        by_request = list(zip(self.gateway.sent, self.gateway.auths, strict=True))
        self.assertEqual({auth for (method, _path, _body), auth in by_request if method == 'DELETE'}, {(LIVE_KEY, '')})
        self.assertEqual({auth for (_method, path, _body), auth in by_request if path == '/invoices'}, {('sk_test_new', '')})
        self.assertEqual((self.moyasar.state, cards.mapped('active')), ('test', [False, False]))

    def test_a_failed_gateway_check_after_the_removal_is_reported(self):
        self.cards()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        answers = iter([(200, {'invoices': []}), (401, {})])
        self.gateway.on('GET', '/invoices', lambda _path, _body: next(answers))
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_new'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 2)

    def test_a_new_secret_key_the_gateway_does_not_accept_removes_no_card(self):
        cards = self.cards()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (401, {'message': PROVIDER_SECRET}))
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_mistyped'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
        self.assertNotIn(PROVIDER_SECRET, response.text)
        self.assertFalse(self.gateway.count('DELETE', '/tokens/'))
        self.assertEqual({auth for (_method, path, _body), auth in zip(self.gateway.sent, self.gateway.auths, strict=True)
                          if path == '/invoices'}, {('sk_test_mistyped', '')}, 'the candidate key is the one asked')
        self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True, True]))
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY)

    def test_a_secret_key_is_not_replaced_while_a_charge_waits_for_its_answer(self):
        self.cards(1)
        attempt = self.open_attempt()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))  # Not known, which proves nothing.
        body = {'state': 'test', 'credentials': {'moyasar_secret_key': 'sk_test_new'}, 'remove_cards': True}
        response = self.patch_provider(**body)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'charges_unresolved'))
        self.assertEqual(self.gateway.count('POST', '/payments'), 1, 'the charge is never sent again by a key change')
        self.assertFalse(self.gateway.count('DELETE', '/tokens/'))
        self.assertEqual((self.moyasar.state, self.moyasar.sudo().moyasar_secret_key), ('enabled', LIVE_KEY))
        self.age(attempt, FRESH_ATTEMPT + timedelta(seconds=1))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_of(attempt)))
        self.assertEqual(self.charge()['state'], 'paid')
        self.assertEqual(self.patch_provider(**body).status_code, 200)
        self.assertEqual(self.moyasar.state, 'test')

    def by_key(self, stored, other):
        """A route that answers ``stored`` to the key stored now and ``other`` to any other key."""
        return lambda _path, _body: stored if self.gateway.auths[-1][0] == LIVE_KEY else other

    def test_a_stored_key_the_gateway_refuses_is_replaced_through_the_new_key_for_lookups_and_deletions(self):
        cards = self.cards()
        attempt = self.open_attempt()
        refused = (401, {'message': PROVIDER_SECRET})
        self.gateway.on('GET', '/invoices', self.by_key(refused, (200, {'invoices': []})))
        self.gateway.on('GET', '/payments/', self.by_key(refused, (200, payment_of(attempt))))
        self.gateway.on('DELETE', '/tokens/', self.by_key(refused, (204, {})))
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_new'}, remove_cards=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(PROVIDER_SECRET, response.text)
        self.assertEqual((attempt.state, self.moyasar.state, cards.mapped('active')), ('done', 'test', [False, False]))
        by_request = list(zip(self.gateway.sent, self.gateway.auths, strict=True))
        self.assertEqual({auth for (method, _path, _body), auth in by_request if method == 'DELETE'}, {(LIVE_KEY, ''), ('sk_test_new', '')})
        self.assertEqual(len(self.gateway.posts()), 1, 'nothing was sent again')

    def test_a_payment_the_new_key_does_not_know_is_never_taken_for_unsent(self):
        self.cards(1)
        attempt = self.open_attempt()
        refused = (401, {})
        self.gateway.on('GET', '/invoices', self.by_key(refused, (200, {'invoices': []})))
        self.gateway.on('GET', '/payments/', self.by_key(refused, (404, {})))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_new'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'charges_unresolved'))
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.assertEqual(len(self.gateway.posts()), 1, 'no resend')
        self.assertFalse(self.gateway.count('DELETE', '/tokens/'))
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY)

    def test_a_card_the_new_key_cannot_delete_keeps_the_request_refused(self):
        cards = self.cards(1)
        refused = (401, {})
        self.gateway.on('GET', '/invoices', self.by_key(refused, (200, {'invoices': []})))
        self.gateway.on('DELETE', '/tokens/', self.by_key(refused, (404, {})))  # Another account: "not found" proves nothing.
        response = self.patch_provider(state='test', credentials={'moyasar_secret_key': 'sk_test_new'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'cards_not_removed'))
        self.assertEqual((self.moyasar.state, cards.mapped('active')), ('enabled', [True]))
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY)
        self.assertEqual(cards.provider_ref, 'token_0', 'the gateway id is kept: the gateway may still hold the card')

    def test_a_charge_still_unknown_after_a_day_ends_as_key_replaced_and_the_invoice_answers_unknown(self):
        self.save_card()
        attempt = self.open_attempt()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        body = {'credentials': {'moyasar_secret_key': 'sk_live_replacement'}, 'remove_cards': True}
        self.age(attempt, UNRESOLVED_CHARGE - timedelta(hours=1))
        response = self.patch_provider(**body)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'charges_unresolved'), 'the block lasts a day')
        self.assertEqual(attempt.state, 'draft')
        self.age(attempt, timedelta(hours=2))
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        response = self.patch_provider(**body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'key_replaced'))
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, 'sk_live_replacement')
        self.save_card(token_id='token_after', key_fingerprint=hashlib.sha256(b'sk_live_replacement').hexdigest())
        self.gateway.sent.clear()
        self.service._liwan_cron_resolve_card_charges()
        self.assertFalse(self.gateway.sent, 'nothing asks about an attempt the key change ended')
        result = self.charge()
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('unknown', 'key_replaced', attempt.id))
        self.assertEqual(len(self.attempts()), 1, 'nothing is charged until a person checks the gateway')

    def overdue_attempt(self, document=None):
        """An open attempt of the gateway that is older than a day and that the gateway does not know."""
        attempt = self.open_attempt(document)
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.age(attempt, UNRESOLVED_CHARGE + timedelta(hours=1))
        return attempt

    def test_the_same_secret_key_sent_again_looks_up_and_ends_nothing(self):
        self.save_card()
        attempt = self.overdue_attempt()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        response = self.patch_provider(credentials={'moyasar_secret_key': LIVE_KEY}, remove_cards=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(self.gateway.count('GET', '/payments/'))
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))

    def test_a_refusal_before_the_key_is_written_leaves_an_overdue_attempt_open_and_in_the_cron(self):
        self.save_card()
        attempt = self.overdue_attempt()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        response = self.patch_provider(credentials={'moyasar_secret_key': 'sk_live_replacement'})
        self.assertEqual((response.status_code, response.json()['code']), (422, 'cards_exist'))
        self.assertFalse(self.gateway.count('GET', '/payments/'), 'a refusal that needs no gateway asks it nothing')
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_of(attempt)))
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual(attempt.state, 'done', 'the cron still watches it')

    def test_a_failed_gateway_check_after_the_key_write_leaves_an_overdue_attempt_open(self):
        self.save_card()
        attempt = self.overdue_attempt()
        answers = iter([(200, {'invoices': []}), (401, {})])
        self.gateway.on('GET', '/invoices', lambda _path, _body: next(answers))
        response = self.patch_provider(credentials={'moyasar_secret_key': 'sk_live_replacement'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False), 'ended only with the key')
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY)

    def test_an_attempt_the_gateway_was_asked_about_a_moment_ago_is_not_ended(self):
        self.save_card()
        attempt = self.overdue_attempt()
        attempt.liwan_gateway_checked_at = fields.Datetime.now()
        self.env.flush_all()
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        response = self.patch_provider(credentials={'moyasar_secret_key': 'sk_live_replacement'}, remove_cards=True)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'charges_unresolved'))
        self.assertEqual((attempt.state, self.moyasar.sudo().moyasar_secret_key), ('draft', LIVE_KEY))
        self.assertFalse(self.gateway.count('DELETE', '/tokens/'))

    def test_the_lookups_of_one_request_are_bounded_and_a_repeat_converges(self):
        self.save_card()
        first = self.overdue_attempt()
        second = self.overdue_attempt(self.fresh_invoice())
        self.gateway.on('GET', '/payments/', lambda path, _body: (
            (200, payment_of(first)) if path.endswith(first.liwan_given_id) else (404, {})
        ))
        self.assertEqual(KEY_CHANGE_LOOKUP_BATCH, 50)
        provider = self.moyasar.sudo()
        with patch('odoo.addons.liwan_payments.models.payments_charge_service.KEY_CHANGE_LOOKUP_BATCH', 1):
            attempts = self.service._liwan_charge_open_attempts(provider)
            self.assertEqual(self.service._liwan_charge_clear_for_key_change(attempts, 'sk_live_replacement'), (1, []))
            self.assertEqual(self.gateway.count('GET', '/payments/'), 1)
            self.env.invalidate_all()
            self.assertEqual((first.state, second.state), ('done', 'draft'), 'what was found is settled and kept')
            attempts = self.service._liwan_charge_open_attempts(provider)
            self.assertEqual(
                self.service._liwan_charge_clear_for_key_change(attempts, 'sk_live_replacement'), (0, [(second.id, None)]),
            )

    def test_an_attempt_ended_by_a_key_change_answers_unknown_and_records_a_capture_that_still_arrives(self):
        self.save_card()
        attempt = self.open_attempt()
        attempt._liwan_charge_fail('key_replaced', 'ended')
        self.env.flush_all()
        result = self.service._liwan_charge_finish(attempt.id)
        self.assertEqual((result['state'], result['reason'], result['transaction_id']), ('unknown', 'key_replaced', attempt.id))
        self.service._liwan_charge_finish(attempt.id, payment=payment_of(attempt, 'failed'))
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'key_replaced'))
        self.service._liwan_charge_finish(attempt.id, payment=payment_of(attempt))
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason, attempt.is_post_processed), ('done', 'paid_after_ended', True))
        self.assertEqual(self.invoice.payment_state, 'paid')

    def test_a_refusal_never_overwrites_an_attempt_a_key_change_ended(self):
        self.save_card()
        attempt = self.open_attempt()
        attempt._liwan_charge_fail('key_replaced', 'ended')
        self.env.flush_all()
        result = self.service._liwan_charge_finish(attempt.id, refusal='gateway_refused')
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('error', 'key_replaced'))
        self.assertEqual((result['state'], result['reason']), ('unknown', 'key_replaced'))

    def test_only_off_session_attempts_of_the_gateway_are_ended_by_a_key_change(self):
        self.save_card()
        attempt = self.overdue_attempt()
        other = self.env['payment.provider'].create({'name': 'Another gateway', 'code': 'none'})
        hosted = self.moyasar_transaction()
        hosted.liwan_given_id = str(uuid4())
        self.env.flush_all()
        ids = [(hosted.id, None), (attempt.id, None)]
        self.assertEqual(self.service._liwan_charge_end_for_key_change(ids[:1], self.moyasar), 0)
        self.assertEqual(self.service._liwan_charge_end_for_key_change(ids[1:], other), 0)
        self.assertEqual(self.service._liwan_charge_end_for_key_change([(0, None)], self.moyasar), 0)
        self.env.invalidate_all()
        self.assertEqual((hosted.state, attempt.state), ('draft', 'draft'))
        self.assertEqual(self.service._liwan_charge_end_for_key_change(ids, self.moyasar), 0)
        self.env.invalidate_all()
        self.assertEqual((hosted.state, attempt.state, attempt.liwan_charge_reason), ('draft', 'error', 'key_replaced'))

    def looked_up_payments(self):
        """How many different payments were looked up (a refused stored key repeats each lookup with the new key)."""
        return len({path for method, path, _body in self.gateway.sent if method == 'GET' and path.startswith('/payments/')})

    def test_repeated_requests_end_more_attempts_than_one_batch_looks_up(self):
        self.save_card()
        refused = (401, {})
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.gateway.on('GET', '/payments/', self.by_key(refused, (404, {})))
        self.gateway.on('DELETE', '/tokens/', self.by_key(refused, (204, {})))
        attempts = self.env['payment.transaction'].concat(*(
            self.open_attempt(self.fresh_invoice()) for _count in range(KEY_CHANGE_LOOKUP_BATCH + 10)
        ))
        self.age(attempts, UNRESOLVED_CHARGE + timedelta(hours=1))
        provider = self.moyasar.sudo()
        waiting, endable = self.service._liwan_charge_clear_for_key_change(
            self.service._liwan_charge_open_attempts(provider), 'sk_live_replacement',
        )
        self.env.invalidate_all()
        self.assertEqual((waiting, len(endable)), (10, KEY_CHANGE_LOOKUP_BATCH), 'the request is refused')
        self.assertEqual(self.looked_up_payments(), KEY_CHANGE_LOOKUP_BATCH, 'one batch is looked up')
        self.assertEqual(len(attempts.filtered('liwan_gateway_checked_at')), KEY_CHANGE_LOOKUP_BATCH, 'and stamped as asked')
        waiting, endable = self.service._liwan_charge_clear_for_key_change(
            self.service._liwan_charge_open_attempts(provider), 'sk_live_replacement',
        )
        self.assertEqual((waiting, len(endable)), (KEY_CHANGE_LOOKUP_BATCH, 10), 'the ones asked a moment ago wait')
        self.assertEqual(self.looked_up_payments(), KEY_CHANGE_LOOKUP_BATCH + 10, 'the never-asked ones came first')
        self.env.cr.execute('UPDATE payment_transaction SET liwan_gateway_checked_at = liwan_gateway_checked_at - %s', [FRESH_ATTEMPT * 2])
        self.env.invalidate_all()
        response = self.patch_provider(credentials={'moyasar_secret_key': 'sk_live_replacement'}, remove_cards=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(attempts.mapped('state')), {'error'})
        self.assertEqual(set(attempts.mapped('liwan_charge_reason')), {'key_replaced'})
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, 'sk_live_replacement')

    def test_cron_asked_attempts_beyond_the_batch_end_as_key_replaced_without_refusing_the_change(self):
        self.save_card()
        refused = (401, {})
        self.gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        self.gateway.on('GET', '/payments/', self.by_key(refused, (404, {})))
        self.gateway.on('DELETE', '/tokens/', self.by_key(refused, (204, {})))
        attempts = self.env['payment.transaction'].concat(*(
            self.open_attempt(self.fresh_invoice()) for _count in range(KEY_CHANGE_LOOKUP_BATCH + 10)
        ))
        self.age(attempts, UNRESOLVED_CHARGE + timedelta(hours=1))
        # The cron stamped every attempt when it asked about it, even when the stored key was refused.
        self.env.cr.execute(
            'UPDATE payment_transaction SET liwan_gateway_checked_at = now() at time zone %s - %s WHERE id IN %s',
            ['utc', FRESH_ATTEMPT * 2, tuple(attempts.ids)],
        )
        self.env.invalidate_all()
        response = self.patch_provider(credentials={'moyasar_secret_key': 'sk_live_replacement'}, remove_cards=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.looked_up_payments(), KEY_CHANGE_LOOKUP_BATCH, 'only one batch is looked up')
        self.assertEqual(set(attempts.mapped('state')), {'error'})
        self.assertEqual(set(attempts.mapped('liwan_charge_reason')), {'key_replaced'})
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, 'sk_live_replacement')


class CommittedChargeCase(TransactionCase):
    """Real cursors, as the reconciliation race tests use: what these runs commit stays committed until discarded."""

    def payment_policy_values(self, env):
        """Every policy field changed by committed payment fixture initialization or hold tests."""
        profile = env.ref('liwan_platform.tenant_profile')
        return {key: deepcopy(profile[key]) for key in (
            'status', 'suspension_reason', 'is_demo', 'demo_expires_at', 'valid_until', 'features',
            'retained_read_features', 'terminology', 'support_access_enabled', 'policy_revision', 'quota_revision',
        )}

    def snapshot_payment_policy(self, context):
        """Register a complete, once-only restore before any fixture write can commit."""
        with self.registry.cursor() as cursor:
            pending = {'values': self.payment_policy_values(api.Environment(cursor, SUPERUSER_ID, context))}
        self.addCleanup(self.restore_payment_policy, context, pending)
        return pending

    def snapshot_payment_runtime(self, context):
        """Keep native provider activation's shared state before the fixture commits it."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            methods = env['payment.method'].with_context(active_test=False).search([])
            lines = env['account.payment.method.line'].search([]).read(
                ['name', 'payment_provider_id', 'journal_id', 'payment_method_id', 'payment_account_id'], load=None,
            )
            pending = {'values': {
                'cron_active': env.ref('payment.cron_post_process_payment_tx').active,
                'sar_active': env.ref('base.SAR').active,
                'methods': {method.id: method.active for method in methods},
                'method_lines': {line.pop('id'): line for line in lines},
            }}
        self.addCleanup(self.restore_payment_runtime, context, pending)
        return pending

    def restore_payment_runtime(self, context, pending):
        """Restore once; a provider unlink does not undo cron, method or journal-line changes."""
        values = pending['values']
        if values is None:
            return
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            for method in env['payment.method'].browse(list(values['methods'])):
                active = values['methods'][method.id]
                if method.active != active:
                    method.active = active
            for line_id, original in values['method_lines'].items():
                line = env['account.payment.method.line'].browse(line_id)
                current = line.read(list(original), load=None)[0]
                changed = {field: value for field, value in original.items() if current[field] != value}
                if changed:
                    line.write(changed)
            env.ref('base.SAR').active = values['sar_active']
            env.ref('payment.cron_post_process_payment_tx').active = values['cron_active']
            cursor.commit()
        pending['values'] = None

    def committed_world(self):
        """Commit a live Moyasar gateway, a customer with a saved card and a posted 115 SAR invoice."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        if not os.environ.get(KEYS_ENV):
            key = base64.urlsafe_b64encode(os.urandom(32)).decode()
            self.enterContext(patch.dict(os.environ, {KEYS_ENV: f'k1:{key}', KEY_ID_ENV: 'k1'}))
        company_id = self.env.ref('base.main_company').id
        context = {'allowed_company_ids': [company_id]}
        label = f'Saved card committed {uuid4().hex}'
        policy_restore = self.snapshot_payment_policy(context)
        runtime_restore = self.snapshot_payment_runtime(context)
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            profile = env.ref('liwan_platform.tenant_profile')
            service = env['liwan.entitlement.service']
            if not service._liwan_feature_included('payments.enabled'):
                profile._liwan_initialize_legacy_policy(env['liwan.feature.registry']._liwan_installed_module_ids())
                if not service._liwan_feature_included('payments.enabled'):
                    profile.with_context(**{OPERATOR_CONTEXT: True}).write({
                        'features': {**profile.features, 'payments.enabled': True},
                    })
            sar = env.ref('base.SAR')
            sar.active = True
            provider = env['payment.provider'].create({
                'name': label, 'code': 'moyasar', 'company_id': company_id, **CREDENTIALS,
                'payment_method_ids': [Command.set([env.ref('payment.payment_method_card').id])],
            })
            provider.write({'state': 'enabled', 'is_published': True})  # stock activates its payment methods
            cursor.commit()  # A card is saved against the gateway as committed (``_liwan_payments_committed_key_state``).
            partner = env['res.partner'].create({'name': label, 'company_id': company_id})
            card = env['payment.token']._liwan_save_card(partner, provider, gateway_token(label), CONSENT)
            move = env['account.move'].create({
                'move_type': 'out_invoice', 'partner_id': partner.id, 'currency_id': sar.id, 'company_id': company_id,
                'invoice_date': '2026-10-28', 'invoice_date_due': '2026-11-27',
                'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 115.0, 'tax_ids': []})],
            })
            move.action_post()
            world = SimpleNamespace(
                context=context, label=label, provider_id=provider.id, partner_id=partner.id, card_id=card.id,
                move_id=move.id,
                policy_restore=policy_restore,
                runtime_restore=runtime_restore,
            )
            cursor.commit()
        return world

    def discard(self, world):
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                move = env['account.move'].browse(world.move_id)
                transactions = env['payment.transaction'].search([('partner_id', '=', world.partner_id)])
                transactions.unlink()
                env['payment.token'].with_context(active_test=False).search([('partner_id', '=', world.partner_id)]).unlink()
                method_lines = env['account.payment.method.line'].search([('payment_provider_id', '=', world.provider_id)])
                original_lines = world.runtime_restore['values']['method_lines']
                created_lines = method_lines - env['account.payment.method.line'].browse(list(original_lines))
                env['payment.provider'].browse(world.provider_id).unlink()
                env.invalidate_all()
                created_lines.unlink()
                move.with_context(force_delete=True).unlink()
                env['res.partner'].browse(world.partner_id).unlink()
                cursor.commit()
        finally:
            try:
                self.restore_payment_runtime(world.context, world.runtime_restore)
            finally:
                self.restore_payment_policy(world.context, world.policy_restore)

    def restore_payment_policy(self, context, pending):
        """Restore once, including when a committed fixture fails before returning its world."""
        if pending['values'] is None:
            return
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            values = deepcopy(pending['values'])
            # Odoo's Json fields read empty objects/lists as False; policy validators accept None instead.
            for key in ('features', 'retained_read_features', 'terminology'):
                values[key] = values[key] or None
            env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write(values)
            cursor.commit()
        pending['values'] = None

    def call(self, world):
        """One charge call from a caller of its own, on a real cursor."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            invoice = env['account.move'].browse(world.move_id)
            return env['liwan.payments.service']._liwan_charge_invoice(invoice)

    def attempts(self, world):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            return [(tx.state, tx.liwan_charge_reason) for tx in env['payment.transaction'].search([
                ('partner_id', '=', world.partner_id), ('operation', '=', 'offline'),
            ], order='id')]


@tagged('post_install', '-at_install', 'liwan')
class TestOffSessionChargeConcurrency(CommittedChargeCase):

    def test_a_call_that_finds_the_invoice_locked_is_busy_and_sends_nothing(self):
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as holder:
                    held = api.Environment(holder, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id)
                    held.lock_for_update(allow_referencing=True)
                    busy = self.call(world)
                    holder.rollback()
                self.assertEqual(busy, {'state': 'refused', 'reason': 'busy', 'transaction_id': None})
                self.assertFalse(gateway.posts())
                self.assertEqual(self.attempts(world), [])
                with self.registry.cursor() as holder:
                    held = api.Environment(holder, SUPERUSER_ID, world.context)['payment.token'].browse(world.card_id)
                    held.lock_for_update(allow_referencing=True)
                    self.assertEqual(self.call(world)['reason'], 'busy', 'a card being removed is not charged')
                    holder.rollback()
                self.assertFalse(gateway.posts())
        finally:
            self.discard(world)

    def test_two_calls_in_one_window_issue_exactly_one_request(self):
        """The second call runs while the first one's request is on its way: it reads the first's committed attempt."""
        world = self.committed_world()
        gateway = FakeGateway()
        inner = []

        def post(_path, body):
            if not inner:
                inner.append(self.call(world))
            return 201, payment_for(body, 'failed', source={'response_code': '51'})
        gateway.on('POST', '/payments', post)
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                outer = self.call(world)
            self.assertEqual((inner[0]['state'], inner[0]['reason']), ('in_progress', 'in_progress'))
            self.assertEqual((outer['state'], outer['reason'], outer['response_code']), ('failed', 'declined', '51'))
            self.assertEqual(inner[0]['transaction_id'], outer['transaction_id'])
            self.assertEqual(len(gateway.posts()), 1)
            self.assertEqual(self.attempts(world), [('error', 'declined')])
        finally:
            self.discard(world)

    def test_a_charge_survives_the_rollback_of_its_caller(self):
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('POST', '/payments', lambda _path, _body: (502, {}))
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    result = env['liwan.payments.service']._liwan_charge_invoice(env['account.move'].browse(world.move_id))
                    cursor.rollback()
            self.assertEqual(result['state'], 'unknown')
            self.assertEqual(self.attempts(world), [('draft', False)], 'the record of the request is not lost')
            self.assertEqual(len(gateway.posts()), 1)
        finally:
            self.discard(world)

    def test_a_charge_changes_the_invoice_row_so_a_hosted_start_on_an_older_snapshot_cannot_miss_it(self):
        """The hosted start locks the invoice on a repeatable-read snapshot; Postgres refuses that lock after a change."""
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('POST', '/payments', lambda _path, _body: (502, {}))
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as snapshot:
                    held = api.Environment(snapshot, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id)
                    before = held.write_date
                    self.assertEqual(self.call(world)['state'], 'unknown')
                    with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                        held.lock_for_update(allow_referencing=True)
                    snapshot.rollback()
                with self.registry.cursor() as cursor:
                    moved = api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id).write_date
            self.assertGreater(moved, before)
        finally:
            self.discard(world)

    def test_the_cards_removed_before_a_failure_stay_removed(self):
        """Each removal commits on a cursor of its own: the caller's later failure restores no card."""
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    released = env['payment.provider'].browse(world.provider_id)._liwan_payments_release_cards(
                        {'moyasar_secret_key': 'sk_test_new'}, 'test', True,
                    )
                    cursor.rollback()
            self.assertEqual(released[:2], (1, 0))
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                card = env['payment.token'].with_context(active_test=False).browse(world.card_id)
                self.assertEqual((card.active, card.provider_ref, card.payment_details), (False, f'removed:{card.id}', False))
        finally:
            self.discard(world)

    def overdue_attempt_of(self, world, gateway):
        """Commit an attempt of the world's invoice that the gateway never answered and that is older than a day."""
        gateway.on('POST', '/payments', lambda _path, _body: (502, {}))
        with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
            self.assertEqual(self.call(world)['state'], 'unknown')
        with self.registry.cursor() as cursor:
            cursor.execute(
                'UPDATE payment_transaction SET create_date = create_date - %s WHERE partner_id = %s',
                [UNRESOLVED_CHARGE + timedelta(hours=1), world.partner_id],
            )

    def change_key(self, world, *, rollback=False):
        """One request's work as a caller of its own: decide in ``release_cards``, then write the key and end the charges."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            provider = env['payment.provider'].browse(world.provider_id)
            values = {'moyasar_secret_key': 'sk_live_replacement'}
            *_, endable = provider._liwan_payments_release_cards(values, 'enabled', True)
            provider._liwan_payments_set_credentials(values, endable)
            if rollback:
                cursor.rollback()
        return endable

    def test_the_overdue_attempts_end_with_the_key_write_and_a_rollback_keeps_them_open(self):
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        try:
            self.overdue_attempt_of(world, gateway)
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                endable = self.change_key(world, rollback=True)
                self.assertEqual(len(endable), 1)
                self.assertEqual(self.attempts(world), [('draft', False)], 'the endings roll back with the key')
                self.change_key(world)
            self.assertEqual(self.attempts(world), [('error', 'key_replaced')])
        finally:
            self.discard(world)

    def test_a_payment_found_while_its_row_was_locked_is_settled_not_ended(self):
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_for(gateway.last_post, 'paid')))
        gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
        gateway.on('DELETE', '/tokens/', lambda _path, _body: (204, {}))
        try:
            self.overdue_attempt_of(world, gateway)
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as holder:
                    tx = api.Environment(holder, SUPERUSER_ID, world.context)['payment.transaction'].search(
                        [('partner_id', '=', world.partner_id)],
                    )
                    tx.lock_for_update(allow_referencing=True)
                    with self.registry.cursor() as cursor:
                        env = api.Environment(cursor, SUPERUSER_ID, world.context)
                        provider = env['payment.provider'].browse(world.provider_id)
                        values = {'moyasar_secret_key': 'sk_live_replacement'}
                        *_, endable = provider._liwan_payments_release_cards(values, 'enabled', True)
                        cursor.rollback()
                    holder.rollback()
                self.assertEqual([payment is not None for _id, payment in endable], [True], 'the answer travels to the ending')
                self.assertEqual(self.attempts(world), [('draft', False)])
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    triggers = env['ir.cron.trigger'].search_count([('cron_id', '=', env.ref('payment.cron_post_process_payment_tx').id)])
                    env['payment.provider'].browse(world.provider_id)._liwan_payments_set_credentials(values, endable)
                    self.assertGreater(
                        env['ir.cron.trigger'].search_count([('cron_id', '=', env.ref('payment.cron_post_process_payment_tx').id)]),
                        triggers, 'the post-processing cron records the settled payment even when the gateway goes off',
                    )
            self.assertEqual(self.attempts(world), [('done', False)])
        finally:
            self.discard(world)

    def test_a_replay_that_finds_the_authentication_hint_already_set_still_ends_the_overdue_attempt(self):
        """A rewrite of the hint would move ``write_date`` and fail the row lock of a request on an older snapshot."""
        world = self.committed_world()
        gateway = FakeGateway()
        values = {'moyasar_secret_key': 'sk_live_replacement'}
        try:
            self.overdue_attempt_of(world, gateway)
            refused = (401, {})
            demand = (200, payment_for(
                gateway.last_post, 'initiated', source={'type': 'token', 'transaction_url': 'https://3ds.example.test/page'},
            ))

            def by_key(stored, other):
                return lambda _path, _body: stored if gateway.auths[-1][0] == LIVE_KEY else other
            gateway.on('GET', '/payments/', by_key(refused, demand))
            gateway.on('POST', '/payments/', by_key(refused, (200, {})))
            gateway.on('GET', '/invoices', lambda _path, _body: (200, {'invoices': []}))
            gateway.on('DELETE', '/tokens/', by_key(refused, (204, {})))

            def request(cursor):
                provider = api.Environment(cursor, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                self.assertTrue(provider.state)  # The request's snapshot starts here, before any lookup.
                *_, endable = provider._liwan_payments_release_cards(values, 'enabled', True)
                provider._liwan_payments_set_credentials(values, endable)

            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as cursor, self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    request(cursor)  # The first lookup sets the hint after the snapshot: the lock refuses.
                self.assertEqual(self.attempts(world), [('draft', 'authentication_required')])
                with self.registry.cursor() as cursor:
                    request(cursor)  # The replay finds the hint set and writes nothing.
            self.assertEqual(self.attempts(world), [('error', 'key_replaced')])
            with self.registry.cursor() as cursor:
                provider = api.Environment(cursor, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                self.assertEqual(provider.moyasar_secret_key, 'sk_live_replacement')
        finally:
            self.discard(world)

    def test_a_card_is_never_saved_or_charged_inside_a_change_of_the_gateway(self):
        world = self.committed_world()
        gateway = FakeGateway()
        gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as change:
                    changing = api.Environment(change, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                    self.assertTrue(changing._liwan_payments_hold_exclusive())
                    with self.registry.cursor() as cursor:
                        env = api.Environment(cursor, SUPERUSER_ID, world.context)
                        provider = env['payment.provider'].browse(world.provider_id)
                        self.assertFalse(provider._liwan_payments_hold_shared())
                        partner = env['res.partner'].browse(world.partner_id)
                        with self.assertRaises(CardRefused) as caught:
                            env['payment.token']._liwan_save_card(partner, provider, gateway_token('token_new'), CONSENT)
                        self.assertEqual(caught.exception.reason, 'provider_busy')
                        charge = env['liwan.payments.service']._liwan_charge_invoice(env['account.move'].browse(world.move_id))
                        self.assertEqual((charge['state'], charge['reason']), ('refused', 'busy'))
                        cursor.rollback()
                    change.rollback()
                self.assertFalse(gateway.posts())
                self.assertEqual(self.attempts(world), [])
        finally:
            self.discard(world)

    def test_a_change_of_the_gateway_is_refused_while_a_card_is_being_saved(self):
        world = self.committed_world()
        try:
            with self.registry.cursor() as saving:
                saved = api.Environment(saving, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                self.assertTrue(saved._liwan_payments_hold_shared())
                with self.registry.cursor() as change:
                    changing = api.Environment(change, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                    with self.assertRaises(ApiError) as caught:
                        _hold_provider(changing)
                    self.assertEqual((caught.exception.status, caught.exception.code), (409, 'provider_busy'))
                    change.rollback()
                saving.rollback()
            with self.registry.cursor() as change:
                changing = api.Environment(change, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id)
                _hold_provider(changing)
                change.rollback()
        finally:
            self.discard(world)

    def test_a_request_is_signed_with_the_key_committed_now_not_the_one_a_stale_transaction_holds(self):
        world = self.committed_world()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                stale = env['payment.provider'].browse(world.provider_id)
                self.assertEqual(stale.moyasar_secret_key, LIVE_KEY, 'this transaction has read the old key')
                with self.registry.cursor() as change:
                    api.Environment(change, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id).write(
                        {'moyasar_secret_key': 'sk_live_another_account'},
                    )
                    change.commit()
                gateway = env['liwan.payments.service']._liwan_charge_gateway(world.provider_id, world.context['allowed_company_ids'][0])
                self.assertEqual(stale._build_request_auth(), (LIVE_KEY, ''), 'the cached key is the replaced one')
                self.assertEqual(gateway._build_request_auth(), ('sk_live_another_account', ''))
        finally:
            self.discard(world)

    def test_a_token_fetched_before_the_key_changed_is_not_saved_after_it(self):
        """The save re-reads the committed key under the lock: a change that committed meanwhile refuses the token."""
        world = self.committed_world()
        fetched = gateway_token('token_before_the_change')
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                stale = env['payment.provider'].browse(world.provider_id)
                self.assertEqual(stale.moyasar_secret_key, LIVE_KEY, 'this request has read the old key')
                with self.registry.cursor() as change:
                    api.Environment(change, SUPERUSER_ID, world.context)['payment.provider'].browse(world.provider_id).write(
                        {'moyasar_secret_key': 'sk_live_another_account'},
                    )
                    change.commit()
                with self.assertRaises(CardRefused) as caught:
                    env['payment.token']._liwan_save_card(env['res.partner'].browse(world.partner_id), stale, fetched, CONSENT)
                self.assertEqual(caught.exception.reason, 'provider_changed')
                cursor.rollback()
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                self.assertEqual(env['payment.token'].search_count([('provider_ref', '=', 'token_before_the_change')]), 0)
        finally:
            self.discard(world)
