# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, timedelta
from types import SimpleNamespace

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import LiwanPayerCase, branch_values
from .test_gateway_callbacks import captured_logs
from .test_moyasar import CARD_NAME, LIVE_KEY, WEBHOOK_SECRET, MoyasarFixture
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models import statement_service
from odoo.addons.liwan_payments.models.card_setup_service import (
    STATE_TIME_FORMAT,
    CardRefusal,
    CardSetupRefused,
)

PUBLISHABLE_KEY = 'pk_live_moyasar_public_by_design'
TOKEN_ID = 'token_9d1c2e7a3b4f'
SETUP_KEYS = {'provider_id', 'publishable_key', 'callback_url', 'state', 'metadata'}
CARD_KEYS = {'id', 'brand', 'last_four'}
PAYMENTS_LOGGER = 'odoo.addons.liwan_payments'
PROVIDER_LOGGER = 'odoo.addons.payment.models.payment_provider'
SETUP = 'liwan.payments.card.setup'


def gateway_token(state, status='active', token_id=TOKEN_ID, **overrides):
    """What ``GET /tokens/{id}`` answers: the card's public details and the metadata the browser sent."""
    return {
        'id': token_id, 'status': status, 'brand': 'visa', 'funding': 'credit', 'country': 'SA', 'month': '12',
        'year': '2030', 'name': CARD_NAME, 'last_four': '1111', 'metadata': {'liwan_setup': state}, **overrides,
    }


class CardSetupFixture(MoyasarFixture):
    """A live Moyasar gateway that saves cards, a customer's statement link and a stub for the token lookup (no network)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()
        cls.moyasar.sudo().write({'moyasar_publishable_key': PUBLISHABLE_KEY})
        cls.env['liwan.payments.settings'].create({'company_id': cls.env.company.id, 'statement_cards': True})
        cls.statement, cls.statement_token = cls.statement_link()

    def setUp(self):
        super().setUp()
        # These tests send more requests a minute than one link may; the budget has its own tests (test_statement.py).
        self.patch(statement_service, 'GATEWAY_LIMIT', statement_service.STATEMENT_LIMIT)
        self.tokens = {}
        self.fetched = []

        def fetch(provider, token_id):
            self.fetched.append(token_id)
            if token_id not in self.tokens:
                message = "Moyasar returned 404"
                raise ValidationError(message)
            answer = self.tokens[token_id]
            if isinstance(answer, Exception):
                raise answer
            # The real lookup stamps the digest of the key that fetched the token (``_liwan_moyasar_fetch_token``).
            if isinstance(answer, dict):
                return {**answer, 'key_fingerprint': provider._liwan_moyasar_key_fingerprint()}
            return answer
        self.patch(type(self.env['payment.provider']), '_liwan_moyasar_fetch_token', fetch)

    def saved_cards(self, partner=None):
        return self.env['payment.token'].with_context(active_test=False).search([
            ('provider_id', '=', self.moyasar.id), ('partner_id', '=', (partner or self.customer).id),
        ])

    @staticmethod
    def setup_url(statement, suffix='card-setups'):
        return f'/api/v1/public/payments/statements/{statement.id}/{suffix}'

    def begin(self, link=None, **overrides):
        statement, token = link or (self.statement, self.statement_token)
        body = {'access_token': token, 'provider_id': self.moyasar.id, 'consent': True, **overrides}
        return self.api('POST', self.setup_url(statement), json={key: value for key, value in body.items() if value != 'omit'})

    def finish(self, state, link=None, **overrides):
        statement, token = link or (self.statement, self.statement_token)
        body = {
            'access_token': token, 'provider_id': self.moyasar.id, 'state': state, 'token_id': TOKEN_ID, **overrides,
        }
        return self.api('POST', self.setup_url(statement, 'cards'), json={key: value for key, value in body.items() if value != 'omit'})

    def new_state(self, link=None):
        response = self.begin(link)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['state']

    def other_link(self):
        """The statement link of another customer."""
        return self.statement_link(self.env['res.partner'].create({'name': 'Another payer', 'email': 'another@example.test'}))

    def sign(self, partner=None, provider=None, company=None, consent_ago=timedelta(minutes=1), lifetime=timedelta(minutes=30)):
        """A state this server signs for the given parties, valid for ``lifetime`` from ``consent_ago`` before now."""
        consent_at = fields.Datetime.now() - consent_ago
        return self.env[SETUP]._liwan_sign_state(
            partner or self.customer, provider or self.moyasar, company or self.env.company, consent_at, consent_at + lifetime,
        )

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)
        self.assertFalse(self.saved_cards())


@tagged('post_install', '-at_install', 'liwan')
class TestCardSetup(CardSetupFixture, LiwanPayerCase):
    """The payer saves a card in two public steps; only the gateway's own answer for this setup attaches one."""

    def test_a_branch_document_uses_only_a_gateway_of_its_own_company(self):
        """A card takes its gateway's company, and a charge of the document accepts only a card of the document's own."""
        branch = self.env['res.company'].create(branch_values('Card branch', self.env.company))
        service = self.env[SETUP]
        for company, allowed in ((branch, False), (self.env.company, True)):
            with self.subTest(company=company.name):
                document = SimpleNamespace(company_id=company)
                if allowed:
                    self.assertEqual(service._liwan_provider(document, self.moyasar.id), self.moyasar)
                else:
                    with self.assertRaises(CardSetupRefused) as caught:
                        service._liwan_provider(document, self.moyasar.id)
                    self.assertEqual(caught.exception.refusal, CardRefusal.CARDS_UNAVAILABLE)

    def test_the_setup_answers_what_the_browser_sends_the_gateway(self):
        response = self.begin()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        body = response.json()
        self.assertEqual(set(body), SETUP_KEYS)
        self.assertEqual((body['provider_id'], body['publishable_key']), (self.moyasar.id, PUBLISHABLE_KEY))
        self.assertEqual(body['metadata'], {'liwan_setup': body['state']})
        self.assertTrue(body['callback_url'].endswith('/pay/cards/return'))
        self.assertNotIn('?', body['callback_url'])
        self.assertNotIn(self.statement_token, response.text)
        self.assertNotIn(LIVE_KEY, response.text)
        self.assertNotIn(WEBHOOK_SECRET, response.text)
        self.assertFalse(self.saved_cards())
        self.assertEqual(self.fetched, [])

    def test_a_card_is_saved_only_with_the_consent_literal_true(self):
        for consent in ('omit', None, False, 'true', 1, 'yes', 'on', [], {}, [True]):
            with self.subTest(consent=consent):
                response = self.begin(consent=consent)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'consent_required'), response.text)
        self.assertEqual(self.begin(consent=True).status_code, 200)

    def test_a_saved_card_carries_the_consent_time_from_the_signed_state(self):
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        response = self.finish(state)
        self.assertEqual(response.status_code, 200, response.text)
        card = response.json()['card']
        self.assertEqual(set(card), CARD_KEYS)
        self.assertEqual((card['last_four'], bool(card['brand'])), ('1111', True))
        token = self.saved_cards()
        self.assertEqual((len(token), token.id, token.provider_ref, token.active), (1, card['id'], TOKEN_ID, True))
        self.assertEqual(token.liwan_consent_at, datetime.strptime(state.split('.')[3], STATE_TIME_FORMAT))
        self.assertEqual(self.fetched, [TOKEN_ID])

    def test_the_answers_hold_no_gateway_token_id_card_name_secret_or_state(self):
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        response = self.finish(state)
        for hidden in (TOKEN_ID, CARD_NAME, '4111', LIVE_KEY, WEBHOOK_SECRET, state, PUBLISHABLE_KEY):
            self.assertNotIn(hidden, response.text)
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})

    def test_finishing_again_returns_the_same_card(self):
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        first, second = self.finish(state), self.finish(state)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(len(self.saved_cards()), 1)

    def test_an_expired_state_attaches_nothing_and_asks_the_gateway_nothing(self):
        state = self.sign(consent_ago=timedelta(minutes=45))
        self.tokens[TOKEN_ID] = gateway_token(state)
        self.assert_refused(self.finish(state), 422, 'invalid_state')
        self.assertEqual(self.fetched, [])

    def test_a_tampered_or_malformed_state_attaches_nothing_and_asks_the_gateway_nothing(self):
        state = self.new_state()
        parts = state.split('.')
        far_future = (datetime.now() + timedelta(days=30)).strftime(STATE_TIME_FORMAT)
        other = self.other_link()[0].partner_id
        tampered = {
            'signature': '.'.join([*parts[:-1], ('0' if parts[-1][0] != '0' else '1') + parts[-1][1:]]),
            'expiry': '.'.join([*parts[:4], far_future, parts[5]]),
            'partner': '.'.join([str(other.id), *parts[1:]]),
            'missing part': '.'.join(parts[:-1]),
            'extra part': state + '.0',
            'unsigned': '.'.join(parts[:-1] + ['']),
            'garbage': 'a.b.c.d.e.f',
            'another database secret': '.'.join([*parts[:-1], '0' * 64]),
        }
        for name, value in tampered.items():
            with self.subTest(name=name):
                response = self.finish(value)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_state'), response.text)
        self.assertEqual(self.fetched, [])
        self.assertFalse(self.saved_cards())

    def test_a_state_that_is_not_a_short_signed_text_is_refused_before_anything_is_read(self):
        for value in ('omit', None, '', 5, ['x'], 'أ.ب', 'x' * 300, 'ABC', "1.2\n"):
            with self.subTest(state=value):
                response = self.finish(value)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(self.fetched, [])

    def test_a_state_made_for_another_partner_provider_or_company_is_refused(self):
        company = self.env['res.company'].create({'name': 'Another company'})
        other = self.other_link()[0].partner_id
        for name, state in {
            'partner': self.sign(partner=other),
            'provider': self.sign(provider=self.paymob),
            'company': self.sign(company=company),
        }.items():
            with self.subTest(name=name):
                self.tokens[TOKEN_ID] = gateway_token(state)
                self.assert_refused(self.finish(state), 422, 'invalid_state')
        self.assertEqual(self.fetched, [])

    def test_a_state_begun_by_one_customer_does_not_finish_for_another(self):
        theirs = self.other_link()
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        response = self.finish(state, theirs)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid_state'))
        self.assertFalse(self.saved_cards(theirs[0].partner_id) | self.saved_cards())
        self.assertEqual(self.fetched, [])

    def test_a_gateway_token_of_another_setup_is_never_attached_by_its_id(self):
        state = self.new_state()
        for name, answer in {
            'another state': gateway_token(self.sign(consent_ago=timedelta(minutes=2))),
            'no metadata': {key: value for key, value in gateway_token(state).items() if key != 'metadata'},
            'metadata not an object': gateway_token(state, metadata=state),
            'no liwan_setup': gateway_token(state, metadata={'other': state}),
            'state not a text': gateway_token(state, metadata={'liwan_setup': 5}),
            'another token id': gateway_token(state, token_id='token_someone_else'),
        }.items():
            with self.subTest(name=name):
                self.tokens[TOKEN_ID] = answer
                response = self.finish(state)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'card_mismatch'), response.text)
        self.assertFalse(self.saved_cards())

    def test_a_token_the_gateway_has_not_activated_is_not_saved_until_it_is(self):
        state = self.new_state()
        for status in ('initiated', 'failed', 'inactive', None):
            with self.subTest(status=status):
                self.tokens[TOKEN_ID] = gateway_token(state, status=status)
                self.assert_refused(self.finish(state), 409, 'card_not_active')
        self.tokens[TOKEN_ID] = gateway_token(state)
        self.assertEqual(self.finish(state).status_code, 200)
        self.assertEqual(len(self.saved_cards()), 1)

    def test_a_gateway_that_cannot_confirm_the_token_saves_nothing(self):
        state = self.new_state()
        for name, answer in {
            'unknown token': None,
            'refusal': ValidationError("Moyasar returned 500 and the card 4111111111111111"),
            'not json': ValueError("not json"),
            'not an object': ['token'],
        }.items():
            with self.subTest(name=name):
                if answer is None:
                    self.tokens.clear()
                else:
                    self.tokens[TOKEN_ID] = answer
                response = self.finish(state)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'card_lookup_failed'), response.text)
                self.assertNotIn('4111', response.text)
        self.assertFalse(self.saved_cards())

    def test_a_gateway_token_saved_for_another_customer_is_refused(self):
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        self.assertEqual(self.finish(state).status_code, 200)
        theirs = self.other_link()
        their_state = self.new_state(theirs)
        # Even if the gateway reported the same token carrying the other customer's state, it stays the first customer's.
        self.tokens[TOKEN_ID] = gateway_token(their_state)
        response = self.finish(their_state, theirs)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'card_refused'), response.text)
        self.assertFalse(self.saved_cards(theirs[0].partner_id))
        self.assertEqual(self.saved_cards().partner_id, self.customer)

    def test_only_a_gateway_that_saves_cards_with_a_publishable_key_takes_part(self):
        state = self.sign()
        self.tokens[TOKEN_ID] = gateway_token(state)
        paymob = self.begin(provider_id=self.paymob.id)
        self.assertEqual((paymob.status_code, paymob.json()['code']), (422, 'cards_unavailable'))
        self.assert_refused(self.finish(state, provider_id=self.paymob.id), 422, 'cards_unavailable')
        self.moyasar.sudo().write({'moyasar_publishable_key': False})
        self.assertEqual(self.begin().json()['code'], 'cards_unavailable')
        self.moyasar.sudo().write({'moyasar_publishable_key': PUBLISHABLE_KEY})
        self.assertEqual(self.begin(provider_id=self.moyasar.id + 100000).json()['code'], 'cards_unavailable')
        self.moyasar.sudo().write({'state': 'test', 'is_published': False})
        self.assertEqual(self.begin().json()['code'], 'cards_unavailable')
        self.assert_refused(self.finish(state), 422, 'cards_unavailable')
        self.assertEqual(self.fetched, [])

    def test_a_provider_id_that_is_not_a_small_integer_is_refused(self):
        for value in ('omit', None, 0, -1, 1.5, 'x', '9' * 30, True):
            with self.subTest(provider_id=value):
                self.assertEqual(self.begin(provider_id=value).status_code, 422)
        self.assertEqual(self.begin(provider_id=10 ** 19).status_code, 422)

    def test_a_token_id_that_is_not_a_plain_gateway_id_is_refused_before_the_gateway_is_asked(self):
        state = self.new_state()
        for value in ('omit', None, '', 5, 'token/../x', 'a b', 'token?x=1', 'x' * 129, 'أ', "token_1\n"):
            with self.subTest(token_id=value):
                response = self.finish(state, token_id=value)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(self.fetched, [])

    def test_unknown_fields_are_refused(self):
        state = self.new_state()
        self.assertEqual(self.begin(amount=1).json()['code'], 'unknown_field')
        self.assertEqual(self.finish(state, partner_id=1).json()['code'], 'unknown_field')
        self.assertEqual(self.api('POST', self.setup_url(self.statement), json={'self': 1}).status_code, 422)

    def test_every_refused_access_is_the_same_404_on_both_routes(self):
        state = self.sign()
        responses = [
            self.begin(access_token='wrong-token'),
            self.begin(access_token='x' * 200),
            self.begin(access_token='أ'),
            self.begin(access_token=None),
            self.begin(access_token=self.other_link()[1]),
            self.finish(state, access_token='wrong-token'),
            self.finish(state, access_token='أ'),
            self.api('POST', f'/api/v1/public/payments/statements/{self.statement.id + 100000}/card-setups', json={
                'access_token': self.statement_token, 'provider_id': self.moyasar.id, 'consent': True,
            }),
        ]
        set_probe_feature(self, key='payments.enabled', enabled=False)
        responses += [self.begin(), self.finish(state)]
        for response in responses:
            self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), response.text)
        self.assertEqual(len({response.content for response in responses}), 1)
        self.assertEqual(self.fetched, [])

    def test_no_card_is_saved_where_the_company_lets_no_customer_save_one(self):
        state = self.new_state()
        self.tokens[TOKEN_ID] = gateway_token(state)
        self.env['liwan.payments.settings']._liwan_for(self.env.company).statement_cards = False
        self.assertEqual((self.begin().status_code, self.begin().json()['code']), (422, 'cards_unavailable'))
        self.assert_refused(self.finish(state), 422, 'cards_unavailable')
        self.assertEqual(self.fetched, [])

    def test_the_card_routes_work_the_same_in_both_commercial_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_commercial_mode(mode)
                state = self.new_state()
                self.tokens[TOKEN_ID] = gateway_token(state)
                saved = self.finish(state)
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual(set(saved.json()['card']), CARD_KEYS)
                self.assertEqual(len(self.saved_cards()), 1, 'a replay returns the card already kept')

    def test_no_log_line_repeats_the_card_the_token_id_the_state_or_a_key(self):
        state = self.new_state()
        with captured_logs(PAYMENTS_LOGGER, PROVIDER_LOGGER) as lines:
            self.tokens[TOKEN_ID] = gateway_token(state, status='initiated')
            self.finish(state)
            self.tokens[TOKEN_ID] = ValidationError(f'Moyasar returned 500 for {TOKEN_ID} {CARD_NAME} 4111111111111111')
            self.finish(state)
            self.tokens[TOKEN_ID] = gateway_token(state)
            self.finish(state)
            self.begin()
        logged = '\n'.join(lines)
        for secret in (TOKEN_ID, CARD_NAME, '4111', state, LIVE_KEY, WEBHOOK_SECRET, PUBLISHABLE_KEY):
            self.assertNotIn(secret, logged)
