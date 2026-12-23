# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanPayerCase, LiwanPaymentsCase, company_values
from .test_gateway_callbacks import captured_logs
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_payments.models.payer_service import (
    OPEN_CHECKOUT,
    RECONCILE_AFTER,
    SETTLE_WINDOW,
)
from odoo.addons.liwan_payments.models.payment_provider import (
    MOYASAR_ENCRYPTED_KEY_FIELDS,
    SECRET_PURPOSE,
)

LIVE_KEY = 'sk_live_moyasar_never_returned'
TEST_KEY = 'sk_test_moyasar_never_returned'
WEBHOOK_SECRET = 'moyasar_webhook_secret_never_returned'
CREDENTIALS = {'moyasar_secret_key': LIVE_KEY, 'moyasar_webhook_secret': WEBHOOK_SECRET}
INVOICE_ID = 'a1b2c3d4-0000-4000-8000-00000000inv1'
PAYMENT_ID = 'f0e1d2c3-0000-4000-8000-00000000pay1'
CHECKOUT_URL = 'https://checkout.moyasar.com/invoices/a1b2c3d4'
HOOK = '/api/v1/public/payments/hooks/moyasar/%s'
LIST = '/api/v1/payments/providers'
PAYMENTS_LOGGER = 'odoo.addons.liwan_payments'
PROVIDER_LOGGER = 'odoo.addons.payment.models.payment_provider'
TX_LOGGER = 'odoo.addons.liwan_payments.models.payment_transaction'
MOYASAR_TX_LOGGER = 'odoo.addons.liwan_payments.models.payment_transaction_moyasar'
# What a Moyasar answer carries about the payer and no log line may repeat.
CARD_NAME = 'Nawaf Al-Qahtani'
CARD_NUMBER = '4111-11XX-XXXX-1111'
PROVIDER_SECRET = 'moyasar_answer_detail_never_logged'


class Response:
    """The parts of ``requests.Response`` the stock request helper reads."""

    def __init__(self, url, body, status=200):
        self.url = url
        self.status_code = status
        self.ok = status < 400
        self.reason = 'synthetic'
        self.text = json.dumps(body)
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        if not self.ok:
            raise requests.exceptions.HTTPError(f'{self.status_code}')


def moyasar_payment(status='paid', amount=11500, currency='SAR', payment_id=PAYMENT_ID, invoice_id=INVOICE_ID):
    return {
        'id': payment_id, 'status': status, 'amount': amount, 'currency': currency, 'invoice_id': invoice_id,
        'description': PROVIDER_SECRET,
        'source': {'type': 'creditcard', 'name': CARD_NAME, 'number': CARD_NUMBER, 'message': PROVIDER_SECRET},
    }


class MoyasarFixture:
    """A live Moyasar gateway of the payer company (fake keys) and helpers that answer for Moyasar."""

    @classmethod
    def setup_moyasar(cls):
        cls.moyasar = cls.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', cls.env.company.id),
        ], limit=1)
        cls.moyasar.sudo().write({**CREDENTIALS, 'state': 'enabled', 'is_published': True})

    @classmethod
    def moyasar_transaction(cls, amount=115.0, invoice_id=INVOICE_ID, **link):
        Transaction = cls.env['payment.transaction']
        link = link or {'invoice_ids': [Command.set(cls.customer_invoice(amount).ids)]}
        return Transaction.create({
            'provider_id': cls.moyasar.id,
            'payment_method_id': cls.env.ref('payment.payment_method_card').id,
            'reference': Transaction._compute_reference('moyasar', **link),
            'amount': amount,
            'currency_id': cls.env.ref('base.SAR').id,
            'partner_id': cls.customer.id,
            'operation': 'online_redirect',
            'provider_reference': invoice_id,
            **link,
        })

    @staticmethod
    def moyasar_invoice(tx, payments=(), amount=11500, currency='SAR', invoice_id=INVOICE_ID, reference=None):
        return {
            'id': invoice_id, 'status': 'paid' if any(p['status'] == 'paid' for p in payments) else 'initiated',
            'amount': amount, 'currency': currency, 'url': CHECKOUT_URL,
            'metadata': {'liwan_reference': reference or tx.reference}, 'payments': list(payments),
        }

    def answer_with(self, answer):
        """Answer every Moyasar API call with ``answer`` (an exception is raised), recording each call."""
        self.calls = []

        def send_api_request(provider, method, endpoint, **kwargs):
            self.calls.append((provider.code, method, endpoint))
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.patch(type(self.env['payment.provider']), '_send_api_request', send_api_request)


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarProvider(LiwanPaymentsCase):
    """The Moyasar gateway through the generic providers API: write-only, encrypted keys and a cheap key check."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.moyasar = cls.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', cls.env.company.id),
        ], limit=1)

    def provider_url(self, provider=None, suffix=''):
        return f'{LIST}/{(provider or self.moyasar).id}{suffix}'

    def gateway(self, status=200):
        """Replace the transport only, so the stock request helper and its logging run."""
        calls = []

        def request(method, url, **kwargs):
            calls.append((method, url, kwargs.get('auth')))
            return Response(url, {'invoices': [], 'message': PROVIDER_SECRET}, status=status)
        self.enterContext(patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=request))
        return calls

    def stored(self):
        self.env.flush_all()
        columns = list(MOYASAR_ENCRYPTED_KEY_FIELDS.values())
        self.env.cr.execute(f"SELECT {', '.join(columns)} FROM payment_provider WHERE id = %s", [self.moyasar.id])
        return dict(zip(columns, self.env.cr.fetchone(), strict=True))

    def test_every_company_has_a_moyasar_gateway_in_sar_with_its_stock_methods(self):
        self.assertTrue(self.moyasar)
        self.assertEqual(self.moyasar.available_currency_ids.mapped('name'), ['SAR'])
        self.assertEqual(
            set(self.moyasar.with_context(active_test=False).payment_method_ids.mapped('code')), {'card', 'mada'},
        )
        other = self.env['res.company'].create(company_values('Moyasar company B'))
        self.assertTrue(self.env['payment.provider'].search_count([('code', '=', 'moyasar'), ('company_id', '=', other.id)]))
        self.assertTrue(self.env['account.payment.method'].search_count([('code', '=', 'moyasar')]))

    def test_the_list_shows_moyasar_with_its_credentials_and_no_country(self):
        self.login_admin()
        items = self.api('GET', LIST).json()['items']
        item = next(row for row in items if row['code'] == 'moyasar')
        self.assertEqual((item['id'], item['state'], item['configured']), (self.moyasar.id, 'disabled', False))
        self.assertEqual([entry['field'] for entry in item['credentials']], [*CREDENTIALS, 'moyasar_publishable_key'])
        self.assertEqual((item['account_country'], item['account_country_options']), (None, []))

    def test_credentials_are_write_only_encrypted_and_reported_by_presence(self):
        self.login_admin()
        response = self.api('PATCH', self.provider_url(), json={'credentials': CREDENTIALS})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['credentials'], [
            {'field': 'moyasar_secret_key', 'present': True}, {'field': 'moyasar_webhook_secret', 'present': True},
            {'field': 'moyasar_publishable_key', 'present': False},
        ])
        self.assertTrue(response.json()['configured'])
        listed = self.api('GET', LIST).text
        row = self.stored()
        for value in (*CREDENTIALS.values(), *row.values()):
            self.assertNotIn(value, response.text + listed)
        for field, column in MOYASAR_ENCRYPTED_KEY_FIELDS.items():
            self.assertTrue(row[column].startswith('k1.'))
            self.assertEqual(secret_box.decrypt(self.env, SECRET_PURPOSE, row[column]), CREDENTIALS[field])
        self.env.invalidate_all()
        self.assertEqual(self.moyasar.sudo().moyasar_secret_key, LIVE_KEY)

    def test_the_payments_manager_cannot_read_a_moyasar_secret(self):
        self.moyasar.with_user(self.admin)._liwan_payments_set_credentials(CREDENTIALS)
        manager = self.moyasar.with_user(self.admin)
        for field in (*CREDENTIALS, *MOYASAR_ENCRYPTED_KEY_FIELDS.values()):
            with self.subTest(field=field), self.assertRaises(AccessError):
                manager.read([field])

    def test_switching_on_checks_the_key_with_one_authenticated_read(self):
        calls = self.gateway()
        self.login_admin()
        response = self.api('PATCH', self.provider_url(), json={
            'credentials': {**CREDENTIALS, 'moyasar_secret_key': TEST_KEY}, 'state': 'test',
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(calls, [('GET', 'https://api.moyasar.com/v1/invoices', (TEST_KEY, ''))])
        sync = self.api('POST', self.provider_url(suffix='/sync'))
        self.assertEqual((sync.status_code, sync.json()['status']), (200, 'synced'))
        self.env.invalidate_all()
        self.assertEqual(self.moyasar.state, 'test')

    def test_a_refused_or_wrong_mode_key_keeps_nothing_and_logs_no_key(self):
        self.login_admin()
        for status, key, state in ((401, LIVE_KEY, 'enabled'), (200, TEST_KEY, 'enabled'), (200, LIVE_KEY, 'test')):
            with self.subTest(status=status, key=key, state=state):
                calls = self.gateway(status=status)
                with captured_logs(PAYMENTS_LOGGER, PROVIDER_LOGGER) as lines:
                    response = self.api('PATCH', self.provider_url(), json={
                        'credentials': {**CREDENTIALS, 'moyasar_secret_key': key}, 'state': state,
                    })
                self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
                self.assertEqual(len(calls), 1 if status == 401 else 0)
                text = response.text + '\n'.join(lines)
                for secret in (key, WEBHOOK_SECRET, PROVIDER_SECRET):
                    self.assertNotIn(secret, text)
                self.env.invalidate_all()
                self.assertEqual(self.moyasar.state, 'disabled')
                self.assertFalse(self.stored()['liwan_moyasar_secret_key_enc'])

    def test_another_company_moyasar_is_the_same_404_and_never_listed(self):
        other = self.env['res.company'].create(company_values('Moyasar company C'))
        foreign = self.env['payment.provider'].search([('code', '=', 'moyasar'), ('company_id', '=', other.id)])
        self.login_admin()
        self.assertNotIn(foreign.id, {row['id'] for row in self.api('GET', LIST).json()['items']})
        response = self.api('PATCH', self.provider_url(foreign), json={'credentials': CREDENTIALS})
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        self.assertFalse(foreign.sudo().liwan_moyasar_secret_key_enc)

    def test_the_capability_is_required(self):
        new_test_user(self.env, login='moyasar_emp', password='moyasar_emp_pass_123', groups='liwan_core.group_employee')
        self.authenticate('moyasar_emp', 'moyasar_emp_pass_123')
        for method, url, payload in (
            ('GET', LIST, None), ('PATCH', self.provider_url(), {'credentials': CREDENTIALS}),
            ('POST', self.provider_url(suffix='/sync'), None),
        ):
            with self.subTest(method=method):
                response = self.api(method, url, json=payload)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertFalse(self.stored()['liwan_moyasar_secret_key_enc'])


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarMigration(LiwanPaymentsCase):
    """19.0.1.9.0 gives every root company its Moyasar provider and drops the Paymob-only reconciliation cron."""

    def migration(self):
        path = Path(__file__).parents[1] / 'migrations' / '19.0.1.9.0' / 'post-moyasar-provider.py'
        spec = importlib.util.spec_from_file_location('post_moyasar_provider', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def test_the_upgrade_creates_the_missing_providers_and_removes_the_old_cron(self):
        company = self.env['res.company'].create(company_values('Company before Moyasar'))
        Provider = self.env['payment.provider']
        Provider.search([('code', '=', 'moyasar'), ('company_id', '=', company.id)]).unlink()
        old_cron = self.env['ir.cron'].create({
            'name': 'liwan Payments: reconcile Paymob checkouts that never got an answer',
            'model_id': self.env.ref('payment.model_payment_transaction').id,
            'state': 'code', 'code': 'model.browse()', 'active': False,
        })
        self.env['ir.model.data'].create({
            'module': 'liwan_payments', 'name': 'ir_cron_reconcile_paymob', 'model': 'ir.cron', 'res_id': old_cron.id,
        })
        for _run in range(2):  # a rerun is safe
            self.migration().migrate(self.env.cr, '19.0.1.8.1')
            self.env.invalidate_all()
            self.assertEqual(Provider.search_count([('code', '=', 'moyasar'), ('company_id', '=', company.id)]), 1)
            self.assertFalse(old_cron.exists())
            self.assertFalse(self.env.ref('liwan_payments.ir_cron_reconcile_paymob', raise_if_not_found=False))
        self.assertTrue(self.env.ref('liwan_payments.ir_cron_reconcile_gateway_checkouts').active)

    def test_a_fresh_install_is_left_alone(self):
        self.migration().migrate(self.env.cr, None)


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarCheckout(MoyasarFixture, LiwanPayerCase):
    """The payer starts a hosted Moyasar invoice of the exact amount and is sent to it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()

    def test_the_start_creates_an_invoice_of_exact_halalas_and_redirects_to_it(self):
        self.customer.write({'name': CARD_NAME, 'email': 'nawaf.payer@example.test', 'phone': '+966501112299'})
        sent = []

        def request(method, url, **kwargs):
            sent.append((method, url, kwargs.get('json'), kwargs.get('auth')))
            return Response(url, {'id': INVOICE_ID, 'status': 'initiated', 'url': f'{CHECKOUT_URL}?lang=ar'})
        target = 'odoo.addons.payment.models.payment_provider.requests.request'
        with patch(target, side_effect=request), captured_logs(PAYMENTS_LOGGER, PROVIDER_LOGGER) as lines:
            response = self.api('POST', self.start_url(), json={
                'access_token': self.invoice.access_token, 'provider_id': self.moyasar.id,
                'payment_method_id': self.card.id,
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'redirect': {'method': 'get', 'url': CHECKOUT_URL, 'fields': {'lang': 'ar'}}})
        tx = self.invoice.transaction_ids
        self.assertEqual((tx.provider_id, tx.provider_reference, tx.state), (self.moyasar, INVOICE_ID, 'draft'))
        [(method, url, payload, auth)] = sent
        self.assertEqual((method, url, auth), ('POST', 'https://api.moyasar.com/v1/invoices', (LIVE_KEY, '')))
        self.assertEqual((payload['amount'], payload['currency']), (11500, 'SAR'))
        self.assertEqual(payload['metadata'], {'liwan_reference': tx.reference})
        # Moyasar POSTs an invoice's callback_url unauthenticated; the webhook notifies instead.
        self.assertNotIn('callback_url', payload)
        expires = datetime.strptime(payload['expired_at'], '%Y-%m-%dT%H:%M:%SZ')
        self.assertAlmostEqual(expires, fields.Datetime.now() + OPEN_CHECKOUT, delta=timedelta(minutes=1))
        for name in ('success_url', 'back_url'):
            parsed = urlsplit(payload[name])
            self.assertEqual(parsed.path, '/payment/moyasar/return')
            self.assertEqual(parse_qs(parsed.query), {'reference': [tx.reference]})
        log = '\n'.join(lines)
        for value in (LIVE_KEY, CARD_NAME, 'nawaf.payer@example.test', '+966501112299', CHECKOUT_URL):
            self.assertNotIn(value, log)

    def test_a_refused_start_answers_payment_unavailable_without_gateway_text(self):
        self.answer_with(ValidationError(PROVIDER_SECRET))
        response = self.api('POST', self.start_url(), json={
            'access_token': self.invoice.access_token, 'provider_id': self.moyasar.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertNotIn(PROVIDER_SECRET, response.text)
        self.env.invalidate_all()
        self.assertNotIn(PROVIDER_SECRET, self.invoice.transaction_ids.state_message or '')

    def gateway_by_route(self, answers):
        """Answer each Moyasar call from ``answers`` keyed by ``(method, endpoint)``; an exception is raised."""
        self.calls = []

        def send_api_request(provider, method, endpoint, **kwargs):
            self.calls.append((method, endpoint))
            answer = answers[method, endpoint]
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.patch(type(self.env['payment.provider']), '_send_api_request', send_api_request)

    def start_moyasar(self):
        return self.api('POST', self.start_url(), json={
            'access_token': self.invoice.access_token, 'provider_id': self.moyasar.id, 'payment_method_id': self.card.id,
        })

    def test_a_restart_cancels_the_earlier_invoice_and_its_late_capture_is_still_recorded_once(self):
        first_id, second_id = 'inv-first', 'inv-second'
        self.gateway_by_route({('POST', '/invoices'): {'id': first_id, 'url': CHECKOUT_URL}})
        self.assertEqual(self.start_moyasar().status_code, 200)
        self.env.invalidate_all()
        first = self.invoice.transaction_ids
        first._set_error('declined')  # the payer's card was declined: the document may start again
        self.gateway_by_route({
            ('PUT', f'/invoices/{first_id}/cancel'): {'id': first_id, 'status': 'canceled'},
            ('POST', '/invoices'): {'id': second_id, 'url': CHECKOUT_URL},
        })
        self.assertEqual(self.start_moyasar().status_code, 200)
        self.assertEqual(self.calls, [('PUT', f'/invoices/{first_id}/cancel'), ('POST', '/invoices')])
        self.env.invalidate_all()
        second = self.invoice.transaction_ids - first
        self.assertEqual((second.provider_reference, first.state), (second_id, 'error'))
        # The payer had paid the first invoice before it was cancelled: the money is recorded, once.
        paid = self.moyasar_invoice(first, [moyasar_payment(invoice_id=first_id)], invoice_id=first_id)
        self.gateway_by_route({('GET', f'/invoices/{first_id}'): paid})
        notification = {
            'id': 'evt_late', 'type': 'payment_paid', 'live': True, 'secret_token': WEBHOOK_SECRET,
            'data': moyasar_payment(invoice_id=first_id),
        }
        for _attempt in range(2):
            response = self.url_open(HOOK % 'webhook', data=json.dumps(notification),
                                     headers={'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(first.state, 'done')
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', first.id)]), 1)

    def declined_first_checkout(self):
        """A first Moyasar checkout of the invoice, declined so the document may start another."""
        self.gateway_by_route({('POST', '/invoices'): {'id': 'inv-first', 'url': CHECKOUT_URL}})
        self.assertEqual(self.start_moyasar().status_code, 200)
        self.env.invalidate_all()
        first = self.invoice.transaction_ids
        first._set_error('declined')
        # ``create_date`` is the test transaction's start; place it on the wall clock the release compares with.
        self.env.flush_all()
        self.env.cr.execute('UPDATE payment_transaction SET create_date = %s WHERE id = %s',
                            [fields.Datetime.now(), first.id])
        self.env.invalidate_all()
        return first

    def test_a_refused_cancel_of_an_unpaid_invoice_never_blocks_the_new_checkout(self):
        first = self.declined_first_checkout()
        refusal = ValidationError(f'The payment provider rejected the request.\n{404}')
        self.gateway_by_route({
            ('PUT', '/invoices/inv-first/cancel'): refusal,
            ('GET', '/invoices/inv-first'): self.moyasar_invoice(
                first, [moyasar_payment('failed', invoice_id='inv-first')], invoice_id='inv-first'),
            ('POST', '/invoices'): {'id': 'inv-second', 'url': CHECKOUT_URL},
        })
        with self.assertLogs(MOYASAR_TX_LOGGER, 'WARNING') as logs:
            self.assertEqual(self.start_moyasar().status_code, 200)
        self.assertEqual(self.calls, [
            ('PUT', '/invoices/inv-first/cancel'), ('GET', '/invoices/inv-first'), ('POST', '/invoices'),
        ])
        self.assertEqual(len(logs.output), 1)
        self.assertTrue(logs.output[0].endswith(': 404'), logs.output[0])
        self.assertNotIn(LIVE_KEY, logs.output[0])
        self.env.invalidate_all()
        self.assertEqual(first.state, 'error')
        self.assertEqual(len(self.invoice.transaction_ids), 2)

    def test_a_refused_cancel_of_a_paid_invoice_records_it_and_refuses_the_new_start(self):
        first = self.declined_first_checkout()
        self.gateway_by_route({
            ('PUT', '/invoices/inv-first/cancel'): ValidationError('The payment provider rejected the request.\n400'),
            ('GET', '/invoices/inv-first'): self.moyasar_invoice(
                first, [moyasar_payment(invoice_id='inv-first')], invoice_id='inv-first'),
        })
        with mute_logger(MOYASAR_TX_LOGGER):
            response = self.start_moyasar()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'not_payable'), response.text)
        self.assertEqual(self.calls, [('PUT', '/invoices/inv-first/cancel'), ('GET', '/invoices/inv-first')])
        self.env.invalidate_all()
        self.assertEqual(self.invoice.transaction_ids, first, 'no second checkout was created')
        self.assertEqual((first.state, first.is_post_processed), ('done', True))
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', first.id)]), 1)
        self.assertEqual(self.api('GET', self.summary_url()).json()['status'], 'paid')

    def test_a_refused_cancel_that_cannot_be_fetched_still_lets_the_new_checkout_start(self):
        first = self.declined_first_checkout()
        self.gateway_by_route({
            ('PUT', '/invoices/inv-first/cancel'): ValidationError('The payment provider rejected the request.\n500'),
            ('GET', '/invoices/inv-first'): ValidationError(PROVIDER_SECRET),
            ('POST', '/invoices'): {'id': 'inv-second', 'url': CHECKOUT_URL},
        })
        with self.assertLogs(MOYASAR_TX_LOGGER, 'WARNING') as logs:
            self.assertEqual(self.start_moyasar().status_code, 200)
        self.assertIn(f'{first.reference} (ValidationError)', logs.output[-1])
        self.assertNotIn(PROVIDER_SECRET, '\n'.join(logs.output))

    def test_an_earlier_checkout_whose_invoice_expired_is_not_cancelled(self):
        first = self.declined_first_checkout()
        self.age(first, OPEN_CHECKOUT + timedelta(minutes=1))
        self.gateway_by_route({('POST', '/invoices'): {'id': 'inv-second', 'url': CHECKOUT_URL}})
        self.assertEqual(self.start_moyasar().status_code, 200)
        self.assertEqual(self.calls, [('POST', '/invoices')])


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarCallbacks(MoyasarFixture, LiwanPayerCase):
    """The webhook and the return settle only from the invoice fetched from Moyasar with the tenant's key."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()
        cls.tx = cls.moyasar_transaction(invoice_ids=[Command.set(cls.invoice.ids)])

    def notification(self, secret=WEBHOOK_SECRET, live=True, status='paid', **data):
        body = {
            'id': 'evt_1', 'type': f'payment_{status}', 'live': live, 'account_name': 'merchant',
            'data': {**moyasar_payment(status), **data},
        }
        if secret is not None:
            body['secret_token'] = secret
        return body

    def post(self, body):
        return self.url_open(HOOK % 'webhook', data=json.dumps(body), headers={'Content-Type': 'application/json'})

    def payments(self):
        return self.env['account.payment'].search_count([('payment_transaction_id', '=', self.tx.id)])

    def assert_untouched(self):
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')
        self.assertEqual(self.payments(), 0)

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_a_wrong_or_missing_secret_is_refused_and_nothing_is_fetched(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        for secret in (None, '', 'wrong', WEBHOOK_SECRET + 'x', 'أ'):
            with self.subTest(secret=secret):
                response = self.post(self.notification(secret=secret))
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.calls, [])
        self.assert_untouched()

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_an_event_of_the_other_account_mode_is_refused(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        response = self.post(self.notification(live=False))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.calls, [])
        self.assert_untouched()

    def test_a_paid_webhook_settles_once_and_a_replay_records_nothing(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        response = self.post(self.notification())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.calls, [('moyasar', 'GET', f'/invoices/{INVOICE_ID}')])
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        self.assertIn(self.invoice.payment_state, ('in_payment', 'paid'))
        self.assertEqual(self.post(self.notification()).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.payments(), 1)

    def test_the_webhook_claim_is_never_trusted(self):
        """A notification that says paid while Moyasar reports no captured payment changes nothing."""
        for payments in ([], [moyasar_payment('initiated')], [moyasar_payment('authorized', payment_id='other')]):
            with self.subTest(payments=[p['status'] for p in payments]):
                self.answer_with(self.moyasar_invoice(self.tx, payments))
                self.assertEqual(self.post(self.notification()).status_code, 200)
                self.assert_untouched()

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_an_invoice_of_another_amount_currency_reference_or_id_is_refused(self):
        paid = [moyasar_payment()]
        answers = (
            self.moyasar_invoice(self.tx, paid, amount=100),
            self.moyasar_invoice(self.tx, [moyasar_payment(amount=100)]),
            self.moyasar_invoice(self.tx, paid, currency='USD'),
            self.moyasar_invoice(self.tx, [moyasar_payment(currency='USD')]),
            self.moyasar_invoice(self.tx, paid, reference='another-reference'),
            self.moyasar_invoice(self.tx, paid, invoice_id='another-invoice'),
            self.moyasar_invoice(self.tx, [moyasar_payment(invoice_id='another-invoice')]),
            {**self.moyasar_invoice(self.tx, paid), 'amount': '11500'},
            {**self.moyasar_invoice(self.tx, paid), 'metadata': None},
            {**self.moyasar_invoice(self.tx, paid), 'payments': 'paid'},
            'paid',
        )
        for answer in answers:
            with self.subTest(answer=str(answer)[:80]):
                self.answer_with(answer)
                self.assertEqual(self.post(self.notification()).status_code, 200)
                self.assert_untouched()

    def test_a_declined_payment_marks_the_attempt_failed_and_a_later_capture_settles(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment('failed')]))
        self.assertEqual(self.post(self.notification(status='failed')).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'error')
        self.assertTrue(self.api('GET', self.summary_url()).json()['last_attempt_failed'])
        retry = moyasar_payment(payment_id='pay-retry')
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment('failed'), retry]))
        self.assertEqual(self.post(self.notification(id='pay-retry')).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.payments()), ('done', 1))

    def test_refunded_voided_or_authorized_payments_never_confirm_capture(self):
        for status, expected in (('refunded', 'error'), ('voided', 'error'), ('authorized', 'pending')):
            with self.subTest(status=status):
                tx = self.moyasar_transaction(invoice_id=f'inv-{status}')
                answer = self.moyasar_invoice(tx, [moyasar_payment(status, invoice_id=f'inv-{status}')], invoice_id=f'inv-{status}')
                self.answer_with(answer)
                self.assertIsNone(tx._liwan_moyasar_fetch_and_settle(PAYMENT_ID))
                self.assertEqual(tx.state, expected)
                self.assertFalse(tx.payment_id)

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_an_unreachable_gateway_answers_503_so_moyasar_retries(self):
        self.answer_with(ValidationError(PROVIDER_SECRET))
        response = self.post(self.notification())
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(PROVIDER_SECRET, response.text)
        self.assert_untouched()

    def test_a_payment_no_checkout_started_is_acknowledged_and_changes_nothing(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        for data in ({'invoice_id': None}, {'invoice_id': 'unknown-invoice'}):
            with self.subTest(data=data):
                self.assertEqual(self.post(self.notification(**data)).status_code, 200)
        self.assertEqual(self.calls, [])
        self.assert_untouched()

    def test_a_malformed_notification_is_refused_as_invalid(self):
        complete = self.notification()
        bodies = [
            {**complete, 'live': 'true'}, {**complete, 'type': None}, {**complete, 'secret_token': 5},
            {**complete, 'data': None}, {**complete, 'data': {**complete['data'], 'id': 5}},
            {**complete, 'data': {**complete['data'], 'id': ''}},
            {**complete, 'data': {**complete['data'], 'invoice_id': 5}},
            {**complete, 'data': {**complete['data'], 'invoice_id': 'a\x00b'}},
            {**complete, 'extra': '\ud800'}, [complete],
        ]
        for body in bodies:
            with self.subTest(body=str(body)[:60]):
                response = self.post(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
        self.assert_untouched()

    def test_a_closed_feature_still_records_money_on_its_way(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        self.assertEqual(self.post(self.notification()).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.payments()), ('done', 1))

    def test_no_key_secret_or_payer_data_reaches_the_log(self):
        """The real request helper runs (only the transport is replaced), so stock's logging is exercised."""
        answer = self.moyasar_invoice(self.tx, [moyasar_payment()])
        target = 'odoo.addons.payment.models.payment_provider.requests.request'
        with patch(target, return_value=Response(f'https://api.moyasar.com/v1/invoices/{INVOICE_ID}', answer)), \
                captured_logs(PAYMENTS_LOGGER, PROVIDER_LOGGER, 'odoo.addons.payment', 'werkzeug') as lines:
            response = self.post(self.notification())
        self.assertEqual(response.status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')
        self.assertTrue(lines, 'nothing was logged, so this test would prove nothing')
        log = '\n'.join(lines)
        for value in (LIVE_KEY, WEBHOOK_SECRET, CARD_NAME, CARD_NUMBER, PROVIDER_SECRET):
            self.assertNotIn(value, log)

    def test_the_return_never_settles_from_its_query(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment('initiated')]))
        query = urlencode({'reference': self.tx.reference, 'id': PAYMENT_ID, 'status': 'paid', 'message': 'APPROVED'})
        response = self.url_open(f'{HOOK % "return"}?{query}')
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.calls, [('moyasar', 'GET', f'/invoices/{INVOICE_ID}')])
        self.assert_untouched()

    def test_the_return_settles_from_the_fetched_invoice(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        query = urlencode({'reference': self.tx.reference, 'id': PAYMENT_ID, 'status': 'failed'})  # status unread
        self.assertEqual(self.url_open(f'{HOOK % "return"}?{query}').status_code, 204)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.payments()), ('done', 1))

    def return_url(self, **query):
        return f'{HOOK % "return"}?{urlencode(query)}'

    def test_a_return_without_a_payment_or_for_a_settled_checkout_asks_nothing(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        for query in ({}, {'reference': self.tx.reference}, {'id': PAYMENT_ID}, {'reference': 'unknown', 'id': PAYMENT_ID}):
            with self.subTest(query=query):
                self.assertEqual(self.url_open(self.return_url(**query)).status_code, 204)
        self.assertEqual(self.calls, [])
        self.assert_untouched()
        self.tx._set_done()
        self.assertEqual(self.url_open(self.return_url(reference=self.tx.reference, id=PAYMENT_ID)).status_code, 204)
        self.assertEqual(self.calls, [])

    def test_a_return_asks_moyasar_at_most_once_in_its_interval(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment('initiated')]))
        url = self.return_url(reference=self.tx.reference, id=PAYMENT_ID)
        for _attempt in range(3):
            self.assertEqual(self.url_open(url).status_code, 204)
        self.assertEqual(len(self.calls), 1)
        self.env.invalidate_all()
        self.tx.liwan_gateway_checked_at = fields.Datetime.now() - timedelta(seconds=31)
        self.assertEqual(self.url_open(url).status_code, 204)
        self.assertEqual(len(self.calls), 2)
        self.assert_untouched()

    def test_a_webhook_without_an_invoice_id_is_acknowledged_and_changes_nothing(self):
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        body = self.notification()
        del body['data']['invoice_id']
        self.assertEqual(self.post(body).status_code, 200)
        self.assertEqual(self.calls, [])
        self.assert_untouched()

    def test_a_switched_off_gateway_still_records_a_live_payment_of_its_live_key(self):
        self.moyasar.sudo().write({'state': 'disabled', 'is_published': False})
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        self.assertEqual(self.post(self.notification(live=True)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.payments()), ('done', 1))

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_a_live_event_for_a_test_key_is_refused(self):
        self.moyasar.sudo().write({'moyasar_secret_key': TEST_KEY})
        self.answer_with(self.moyasar_invoice(self.tx, [moyasar_payment()]))
        response = self.post(self.notification(live=True))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.calls, [])
        self.assert_untouched()

    @mute_logger('odoo.addons.liwan_payments.controllers.moyasar')
    def test_a_return_that_cannot_fetch_changes_nothing(self):
        self.answer_with(ValidationError(PROVIDER_SECRET))
        self.assertEqual(self.url_open(self.return_url(reference=self.tx.reference, id=PAYMENT_ID)).status_code, 204)
        self.assertEqual(len(self.calls), 1)
        self.assert_untouched()


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarReconciliation(MoyasarFixture, LiwanPayerCase):
    """The generic reconciliation cron asks Moyasar about its checkouts and settles a capture once."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))

    def checkout(self, aged=RECONCILE_AFTER + timedelta(minutes=1)):
        tx = self.moyasar_transaction()
        self.age(tx, aged)
        return tx

    def reconcile(self):
        self.env['payment.transaction']._liwan_cron_reconcile_checkouts()
        self.env.invalidate_all()

    def test_a_captured_checkout_is_settled_once(self):
        tx = self.checkout()
        self.answer_with(self.moyasar_invoice(tx, [moyasar_payment('failed', payment_id='first'), moyasar_payment('captured')]))
        self.reconcile()
        self.assertEqual(self.calls, [('moyasar', 'GET', f'/invoices/{INVOICE_ID}')])
        self.assertEqual((tx.state, tx.is_post_processed), ('done', True))
        self.assertIn(tx.invoice_ids.payment_state, ('in_payment', 'paid'))
        self.calls.clear()
        self.reconcile()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)

    def test_unknown_or_unsettled_answers_change_nothing(self):
        tx = self.checkout(aged=SETTLE_WINDOW + timedelta(minutes=1))
        answers = (
            {}, 'wrong type', None, self.moyasar_invoice(tx), self.moyasar_invoice(tx, [moyasar_payment('failed')]),
            self.moyasar_invoice(tx, [moyasar_payment('initiated')]), self.moyasar_invoice(tx, [{**moyasar_payment(), 'amount': 115.0}]),
            self.moyasar_invoice(tx, [moyasar_payment(amount=100)]), ValidationError(PROVIDER_SECRET),
        )
        for answer in answers:
            with self.subTest(answer=str(answer)[:80]):
                tx.liwan_gateway_checked_at = False
                self.answer_with(answer)
                with self.assertLogs(TX_LOGGER, 'WARNING') as logs:
                    self.reconcile()
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(tx.state, 'draft')
                self.assertFalse(tx.payment_id)
                warning = json.loads(logs.records[0].getMessage())
                self.assertEqual(warning['provider_order_id'], INVOICE_ID)
                self.assertNotIn(PROVIDER_SECRET, '\n'.join(logs.output))

    def test_both_gateways_are_reconciled_by_the_one_cron(self):
        moyasar_tx = self.checkout()
        paymob_tx = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.customer_invoice().ids)])
        self.age(paymob_tx, RECONCILE_AFTER + timedelta(minutes=1))
        self.answer_with({})
        with mute_logger(TX_LOGGER):
            self.reconcile()
        self.assertEqual({code for code, _method, _endpoint in self.calls}, {'moyasar', 'paymob'})
        self.assertTrue(moyasar_tx.liwan_gateway_checked_at and paymob_tx.liwan_gateway_checked_at)
        self.assertFalse(self.env.ref('liwan_payments.ir_cron_reconcile_paymob', raise_if_not_found=False))
        cron = self.env.ref('liwan_payments.ir_cron_reconcile_gateway_checkouts')
        self.assertEqual(cron.code, 'model._liwan_cron_reconcile_checkouts()')
