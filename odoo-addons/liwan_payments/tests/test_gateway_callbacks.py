# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import logging
from contextlib import contextmanager
from datetime import timedelta
from urllib.parse import quote, quote_plus, urlencode

from psycopg2 import errors as pg_errors

from odoo import Command
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import PAYMOB_CREDENTIALS, LiwanPayerCase
from odoo.addons.liwan_payments.controllers.hooks import STOCK_PAYMOB_LOGGER
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.payment_paymob.controllers.main import PaymobController

HOOK = '/api/v1/public/payments/hooks/paymob/%s'

# The stock controller's logger (imported as STOCK_PAYMOB_LOGGER), the root of the payments addon's own loggers, and the
# access log of the request.
PAYMENTS_LOGGER = 'odoo.addons.liwan_payments'
# The relay's own logger: the one line it writes before it calls stock.
RELAY_LOGGER = f'{PAYMENTS_LOGGER}.controllers.hooks'
ACCESS_LOGGER = 'werkzeug'

# What a live notification carries and no log line may repeat: the card's own digits and the payer's details.
CARD_PAN = '5123456789012345'
PAYER_DATA = {
    'first_name': 'Nawaf',
    'last_name': 'Al-Qahtani',
    'email': 'nawaf.alqahtani@example.sa',
    'phone_number': '+966501234567',
    'street': '7712 King Fahd Road, Riyadh',
}


@contextmanager
def captured_logs(*names, level=logging.INFO):
    """Collect the message of every record the named loggers emit, tolerating a logger that emits none.

    ``assertLogs`` fails a test that expects silence, so a log-hygiene test needs a handler that tolerates
    zero records: the fix filters the stock logger's two payload dumps out before its handlers run. Each
    logger's level and enabled state are restored afterwards.
    """
    lines = []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Collect()
    saved = []
    for name in names:
        logger = logging.getLogger(name)
        saved.append((logger, logger.level, logger.disabled))
        logger.addHandler(handler)
        logger.disabled = False
        if not logger.isEnabledFor(level):
            logger.setLevel(level)
    try:
        yield lines
    finally:
        for logger, previous_level, was_disabled in saved:
            logger.removeHandler(handler)
            logger.setLevel(previous_level)
            logger.disabled = was_disabled


@tagged('post_install', '-at_install', 'liwan')
class TestGatewayCallbacks(LiwanPayerCase):
    """Gateway notifications and returns reach the stock Paymob controller unchanged."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tx = cls.paymob_transaction(115.0, invoice_ids=[Command.set(cls.invoice.ids)])

    def payload(self, amount_cents=11500):
        return {'type': 'TRANSACTION', 'obj': {
            'id': 555001, 'amount_cents': amount_cents, 'created_at': '2026-10-28T10:00:00', 'currency': 'SAR',
            'error_occured': False, 'has_parent_transaction': False, 'integration_id': 1, 'is_3d_secure': True,
            'is_auth': False, 'is_capture': False, 'is_refunded': False, 'is_standalone_payment': True,
            'is_voided': False, 'owner': 1, 'pending': False, 'success': True,
            'order': {'id': int(self.tx.provider_reference), 'merchant_order_id': self.tx.reference},
            'source_data': {'pan': '2346', 'sub_type': 'MasterCard', 'type': 'card'},
            'data': {'message': 'Approved'},
        }}

    def signature(self, payload):
        normalized = PaymobController._normalize_response(payload['obj'], None)
        return PaymobController._compute_signature(normalized, PAYMOB_CREDENTIALS['paymob_hmac_key'])

    def post_webhook(self, payload, signature):
        return self.url_open(
            f'{HOOK % "webhook"}?hmac={signature}', data=json.dumps(payload),
            headers={'Content-Type': 'application/json'},
        )

    def test_a_signed_webhook_pays_the_invoice_in_the_same_request(self):
        payload = self.payload()
        response = self.post_webhook(payload, self.signature(payload))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')
        self.assertTrue(self.tx.is_post_processed)
        self.assertTrue(self.tx.payment_id)
        self.assertIn(self.invoice.payment_state, ('in_payment', 'paid'))
        self.assertEqual(self.api('GET', self.summary_url()).json()['status'], 'paid')
        again = self.post_webhook(payload, self.signature(payload))
        self.assertEqual(again.status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(len(self.env['account.payment'].search([('payment_transaction_id', '=', self.tx.id)])), 1)

    def test_signed_webhook_after_cron_records_one_payment(self):
        payload = self.payload()
        self.age(self.tx, timedelta(minutes=31))
        self.patch(type(self.env['payment.provider']), '_send_api_request',
                   lambda provider, method, endpoint, **kwargs: payload['obj'])
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))
        self.env['payment.transaction']._liwan_cron_reconcile_checkouts()
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', self.tx.id)]), 1)

    def test_cron_after_signed_webhook_records_one_payment(self):
        payload = self.payload()
        self.age(self.tx, timedelta(minutes=31))
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')
        queried = []
        self.patch(type(self.env['payment.provider']), '_send_api_request',
                   lambda provider, method, endpoint, **kwargs: queried.append(kwargs))
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))
        self.env['payment.transaction']._liwan_cron_reconcile_checkouts()
        self.assertEqual(queried, [])
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', self.tx.id)]), 1)

    def test_a_read_only_branch_still_records_a_signed_callback(self):
        """Money already on its way is recorded whatever the state of the branch it was paid to."""
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'pay-ro', 'company_id': self.invoice.company_id.id, 'operation_id': 'op-pay', 'read_only': True,
        })
        self.assertTrue(self.invoice.company_id.liwan_read_only)
        payload = self.payload()
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        self.assertTrue(self.tx.payment_id)

    def test_a_tenant_suspended_for_non_payment_still_records_a_signed_callback(self):
        """Money an end customer already paid is a fact: it is recorded while the tenant is read-only for an unpaid invoice."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        payload = self.payload()
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        self.assertTrue(self.tx.payment_id)

    @mute_logger('odoo.addons.liwan_payments.models.payment_transaction')
    def test_a_failed_post_processing_keeps_a_retry_after_the_last_gateway_is_off(self):
        cron = self.env.ref('payment.cron_post_process_payment_tx')
        self.paymob.sudo().write({'state': 'disabled', 'is_published': False})
        self.env.invalidate_all()
        self.assertFalse(cron.active)

        def failing(transactions):
            message = 'post-processing failed'
            raise RuntimeError(message)
        self.patch(type(self.env['payment.transaction']), '_post_process', failing)
        payload = self.payload()
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', False))
        self.assertTrue(cron.active, 'the cron must stay on while a transaction waits for it')
        self.assertTrue(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]))

    @mute_logger(STOCK_PAYMOB_LOGGER, 'odoo.http')
    def test_a_tampered_or_unsigned_webhook_changes_nothing(self):
        payload = self.payload()
        signature = self.signature(payload)
        tampered = self.payload(amount_cents=1)
        self.assertEqual(self.post_webhook(tampered, signature).status_code, 403)
        unsigned = self.url_open(HOOK % 'webhook', data=json.dumps(payload), headers={'Content-Type': 'application/json'})
        self.assertEqual(unsigned.status_code, 403)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_a_callback_that_processes_nothing_touches_nothing(self):
        triggers = self.env['ir.cron.trigger'].search_count([])
        response = self.url_open(HOOK % 'return')
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.env['ir.cron.trigger'].search_count([]), triggers)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_unknown_gateways_and_kinds_are_not_found(self):
        for path in ('/api/v1/public/payments/hooks/stripe/webhook', HOOK % 'refund', HOOK % 'status'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path, data='{}', headers={'Content-Type': 'application/json'}).status_code, 404)

    @mute_logger(STOCK_PAYMOB_LOGGER)
    def test_the_return_is_processed_and_answers_no_content(self):
        payload = self.payload()
        normalized = PaymobController._normalize_response(payload['obj'], None)
        query = {**normalized, 'hmac': self.signature(payload)}
        response = self.url_open(f'{HOOK % "return"}?' + '&'.join(f'{key}={value}' for key, value in query.items()))
        self.assertEqual(response.status_code, 204)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')

    @mute_logger(STOCK_PAYMOB_LOGGER)
    def test_a_declined_return_marks_last_attempt_failed_and_keeps_document_payable(self):
        payload = self.payload()
        payload['obj']['success'] = False
        payload['obj']['data']['message'] = 'Declined'
        normalized = PaymobController._normalize_response(payload['obj'], None)
        query = {**normalized, 'hmac': self.signature(payload)}
        response = self.url_open(f'{HOOK % "return"}?' + '&'.join(f'{key}={value}' for key, value in query.items()))
        self.assertEqual(response.status_code, 204)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'error')
        summary = self.api('GET', self.summary_url()).json()
        self.assertEqual((summary['status'], summary['last_attempt_failed'], summary['receipt']), ('payable', True, None))

    @mute_logger(RELAY_LOGGER, 'odoo.http')
    def test_a_body_that_is_not_a_json_object_is_refused_before_stock_reads_it(self):
        for body in ('not json', '[1, 2]', '"text"'):
            with self.subTest(body=body):
                response = self.url_open(
                    f'{HOOK % "webhook"}?hmac=x', data=body, headers={'Content-Type': 'application/json'},
                )
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_an_incomplete_notification_is_refused_as_invalid(self):
        complete = self.payload()['obj']
        bodies = [{}, {'obj': None}, {'obj': 'text'}]
        bodies += [{'obj': {**complete, key: value}} for key in ('data', 'order', 'source_data') for value in (None, 'text')]
        bodies.append({'obj': {**complete, 'source_data': {'sub_type': 'MasterCard', 'type': 'card'}}})
        for body in bodies:
            with self.subTest(body=body):
                response = self.post_webhook(body, 'x')
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))
        form = self.url_open(f'{HOOK % "webhook"}?hmac=x', data={'obj': 'text'})
        self.assertEqual((form.status_code, form.json()['code']), (422, 'invalid'))
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_a_non_ascii_signature_is_the_same_404_as_an_unknown_callback(self):
        unknown = self.url_open(HOOK % 'refund')
        payload = self.payload()
        query = {**PaymobController._normalize_response(payload['obj'], None), 'hmac': 'أ'}
        for response in (self.post_webhook(payload, quote('أ')), self.url_open(f'{HOOK % "return"}?{urlencode(query)}')):
            self.assertEqual((response.status_code, response.json()), (404, unknown.json()))
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def assert_invalid(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_a_notification_stock_cannot_dump_sign_or_query_is_refused(self):
        deep = 'leaf'
        for _level in range(2000):
            deep = [deep]
        mutations = [('order', 'merchant_order_id', value) for value in (
            [self.tx.reference], [], {'a': 1}, 5, True, 'a\x00b', '\ud800')]
        mutations += [('source_data', 'pan', '\ud800'), ('source_data', 'pan', 'a\x00b'), ('data', 'message', '\ud800')]
        mutations += [(None, key, value) for key, value in (('currency', '\ud800'), ('owner', '\ud800'), ('extra', deep))]
        for part, key, value in mutations:
            payload = self.payload()
            (payload['obj'][part] if part else payload['obj'])[key] = value
            with self.subTest(part=part, key=key, value=str(value)[:20]):
                self.assert_invalid(self.post_webhook(payload, 'x'))
        for body in ('[' * 100000 + ']' * 100000, '{"obj":' * 100000 + '1' + '}' * 100000):
            self.assert_invalid(self.url_open(
                f'{HOOK % "webhook"}?hmac=x', data=body, headers={'Content-Type': 'application/json'},
            ))
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_parameters_stock_cannot_read_are_refused(self):
        reference = self.tx.reference
        for query in (
            {'merchant_order_id': reference}, {'merchant_order_id': reference, 'hmac': 'x'},
            {'merchant_order_id': 'a\x00b', 'order': '1'}, {'self': '1'},
        ):
            with self.subTest(query=query):
                self.assert_invalid(self.url_open(f'{HOOK % "return"}?{urlencode(query)}'))
        self.assert_invalid(self.url_open(
            f'{HOOK % "webhook"}?self=1', data=json.dumps(self.payload()), headers={'Content-Type': 'application/json'},
        ))
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    @mute_logger(STOCK_PAYMOB_LOGGER, 'odoo.http')
    def test_the_refusals_of_the_relay_are_json(self):
        payload = self.payload()
        bad = self.post_webhook(payload, 'wrong')
        self.assertEqual((bad.status_code, bad.json()['code']), (403, 'forbidden'))
        unknown = self.url_open('/api/v1/public/payments/hooks/stripe/webhook', data='{}', headers={'Content-Type': 'application/json'})
        self.assertEqual((unknown.status_code, unknown.json()['code']), (404, 'not_found'))

    @mute_logger(RELAY_LOGGER)
    def test_post_processing_gives_up_on_a_locked_row_and_the_gateway_still_gets_its_answer(self):
        seen = []

        def locked(transactions):
            self.env.cr.execute('SHOW lock_timeout')
            seen.append(self.env.cr.fetchone()[0])
            message = 'canceling statement due to lock timeout'
            raise pg_errors.LockNotAvailable(message)
        self.patch(type(self.env['payment.transaction']), '_post_process', locked)
        payload = self.payload()
        self.assertEqual(self.post_webhook(payload, self.signature(payload)).status_code, 200)
        self.assertEqual(seen, ['3s'])
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', False))
        cron = self.env.ref('payment.cron_post_process_payment_tx')
        self.assertTrue(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]))

    @mute_logger(STOCK_PAYMOB_LOGGER, 'odoo.http')
    def test_a_refused_notification_leaves_the_transaction_untouched(self):
        payload = self.payload()
        reference = self.tx.provider_reference
        self.assertEqual(self.post_webhook(payload, 'wrong').status_code, 403)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.provider_reference), ('draft', reference))

    def payer_payload(self):
        """The fixture payload carrying what a live notification carries: the PAN and the payer's details."""
        payload = self.payload()
        payload['obj']['source_data']['pan'] = CARD_PAN
        payload['obj']['order']['billing_data'] = dict(PAYER_DATA)
        return payload

    def assert_no_payer_data(self, lines):
        """Fail naming the value a captured line repeated, raw or as the request line percent-encodes it."""
        log = '\n'.join(lines)
        for value in (CARD_PAN, *PAYER_DATA.values()):
            for form in {value, quote(value, safe=''), quote_plus(value)}:
                self.assertNotIn(form, log, f'{form!r} reached a log line:\n{log}')

    def test_the_webhook_log_carries_no_payer_data_or_pan(self):
        """The notification settles as today, and no line of the webhook log repeats what it carries.

        Values used: PAN '5123456789012345', first_name 'Nawaf', last_name 'Al-Qahtani',
        email 'nawaf.alqahtani@example.sa', phone '+966501234567', street '7712 King Fahd Road, Riyadh'.
        """
        payload = self.payer_payload()
        with captured_logs(STOCK_PAYMOB_LOGGER, PAYMENTS_LOGGER) as lines:
            response = self.post_webhook(payload, self.signature(payload))
        self.assertEqual(response.status_code, 200)
        self.assert_no_payer_data(lines)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        self.assertEqual(len(self.env['account.payment'].search([('payment_transaction_id', '=', self.tx.id)])), 1)

    def test_the_return_log_carries_no_payer_data_or_pan(self):
        """The payer's return settles as today, and no line of its log repeats what its query carries.

        The order data comes back flattened in the redirect's query string; the same payer values as the
        webhook test are used. The access log of the relayed request is captured too: werkzeug writes the whole
        request line, percent-encoded query included.
        """
        payload = self.payer_payload()
        query = {
            **PaymobController._normalize_response(payload['obj'], None),
            'hmac': self.signature(payload),
            **{f'billing_data[{field}]': value for field, value in PAYER_DATA.items()},
        }
        with captured_logs(STOCK_PAYMOB_LOGGER, PAYMENTS_LOGGER, ACCESS_LOGGER) as lines:
            response = self.url_open(f'{HOOK % "return"}?{urlencode(query)}')
        self.assertEqual(response.status_code, 204)
        # A positive control: the return does reach the captured log, masked, so silence cannot pass this test.
        self.assertTrue(lines, 'the return wrote no log line, so this test would prove nothing')
        self.assertTrue(
            any(HOOK % 'return' in line and '***' in line for line in lines),
            'no captured line carries the masked return request:\n' + '\n'.join(lines),
        )
        self.assert_no_payer_data(lines)
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'done')
        self.assertEqual(len(self.env['account.payment'].search([('payment_transaction_id', '=', self.tx.id)])), 1)

    def test_the_relay_still_logs_its_own_safe_line(self):
        """The relay logs one line naming the gateway and the kind of callback, and nothing from the payload.

        It logs nothing today, so this asserts the line the fix adds: gateway 'paymob', kind 'webhook'.
        """
        payload = self.payer_payload()
        with captured_logs(PAYMENTS_LOGGER) as addon:
            response = self.post_webhook(payload, self.signature(payload))
        self.assertEqual(response.status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        relay_lines = [line for line in addon if 'paymob' in line.lower() and 'webhook' in line.lower()]
        self.assertEqual(len(relay_lines), 1, addon)
        self.assert_no_payer_data(relay_lines)
