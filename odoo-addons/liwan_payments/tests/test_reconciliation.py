# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import json
import os
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import requests
from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import UserError, ValidationError
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .common import PAYMOB_CREDENTIALS, LiwanOrderCase, company_values
from odoo.addons.liwan_core.models.secret_box import KEY_ID_ENV, KEYS_ENV
from odoo.addons.liwan_payments.controllers.hooks import GatewayCallbackController
from odoo.addons.liwan_payments.models.payer_service import (
    AWAIT_GATEWAY,
    RECONCILE_AFTER,
    RECONCILE_BATCH,
    SETTLE_WINDOW,
)
from odoo.addons.liwan_payments.models.payment_transaction import PROCESSED, Collector
from odoo.addons.payment_paymob.controllers import main as paymob_controller
from odoo.addons.payment_paymob.controllers.main import PaymobController

LOGGER = 'odoo.addons.liwan_payments.models.payment_transaction'
INQUIRY = '/api/ecommerce/orders/transaction_inquiry'
PROVIDER_SECRET = 'paymob_answer_detail_never_logged'
POST_PROCESSING_SECRET = 'accounting_detail_never_logged'
# The payer's own details, as Paymob repeats them in a transaction object: the card's last digits and
# the billing block. Distinctive values, so a leaked one is named without being printed.
PAYER_CARD = '552211'
PAYER_EMAIL = 'paymob.billing@example.test'
PAYER_PHONE = '+966500000111'
PAYER_NAME = 'Bilal'


class PostProcessingFailure(UserError):
    """A failure whose class may be logged and whose message may not: it can carry payer data."""


@tagged('post_install', '-at_install', 'liwan')
class TestPaymobReconciliation(LiwanOrderCase):
    """A checkout whose notification was lost is settled from Paymob's own record, never guessed."""

    def setUp(self):
        super().setUp()
        self.queries = []
        self.answer = None
        self.real_send_api_request = type(self.env['payment.provider'])._send_api_request
        self.patch(type(self.env['payment.provider']), '_send_api_request', self.fake_send_api_request())
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))

    def fake_send_api_request(self):
        def send_api_request(provider, method, endpoint, **kwargs):
            self.queries.append((method, endpoint, kwargs.get('json')))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return send_api_request

    def checkout(self, amount=115.0, aged=RECONCILE_AFTER + timedelta(minutes=1)):
        tx = self.paymob_transaction(amount, invoice_ids=[Command.set(self.customer_invoice(amount).ids)])
        self.age(tx, aged)
        return tx

    @staticmethod
    def paymob_answer(tx, amount_cents=11500, order='987654', reference=None, success=True):
        return {
            'id': 555001, 'amount_cents': amount_cents, 'created_at': '2026-10-28T10:00:00', 'currency': 'SAR',
            'error_occured': False, 'has_parent_transaction': False, 'integration_id': 1, 'is_3d_secure': True,
            'is_auth': False, 'is_capture': False, 'is_refunded': False, 'is_standalone_payment': True,
            'is_voided': False, 'owner': 1, 'pending': False, 'success': success,
            'order': {'id': int(order), 'merchant_order_id': reference or tx.reference},
            'source_data': {'pan': '2346', 'sub_type': 'MasterCard', 'type': 'card'},
            'data': {'message': 'Approved'},
        }

    def reconcile(self):
        self.env['payment.transaction']._liwan_cron_reconcile_checkouts()
        self.env.invalidate_all()

    def assert_safe_warning(self, logs, tx):
        self.assertEqual(len(logs.records), 1, 'expected one structured Paymob operator warning')
        record = logs.records[0]
        if record.msg == '%s' and isinstance(record.args, dict):
            warning = record.args
        else:
            try:
                warning = json.loads(record.getMessage())
            except json.JSONDecodeError:
                self.fail('expected a structured Paymob operator warning, not a plaintext log message')
        self.assertIsInstance(warning, dict)
        self.assertEqual(set(warning), {
            'tenant_database', 'company_id', 'provider_order_id', 'transaction_id', 'reason_code',
        })
        self.assertEqual(str(warning['tenant_database']), self.env.cr.dbname)
        self.assertEqual(str(warning['company_id']), str(tx.company_id.id))
        self.assertEqual(str(warning['provider_order_id']), tx.provider_reference)
        self.assertEqual(str(warning['transaction_id']), str(tx.id))
        self.assertRegex(warning['reason_code'], r'^[a-z][a-z0-9_]*$')
        for secret in (PROVIDER_SECRET, 'payer@example.test', 'egy_sk_test_never_returned', '2346', 'Approved'):
            self.assertNotIn(secret, record.getMessage())

    def test_a_checkout_without_an_answer_is_settled_from_paymob(self):
        tx = self.checkout()
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual(self.queries, [('POST', INQUIRY, {'order_id': 987654})])
        self.assertEqual(tx.state, 'done')

    def test_a_reconciled_payment_is_recorded_on_its_invoice_at_once(self):
        tx = self.checkout()
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual((tx.state, tx.is_post_processed), ('done', True))
        self.assertIn(tx.invoice_ids.payment_state, ('in_payment', 'paid'))

    def test_failed_post_processing_logs_the_exception_class(self):
        """A failed recording names the exception class in the log line; its message never appears."""
        tx = self.checkout()
        tx._process('paymob', self.paymob_notification(tx, 11500))
        self.assertEqual((tx.state, tx.is_post_processed), ('done', False))
        failure = PostProcessingFailure(POST_PROCESSING_SECRET)

        def fail(transaction):
            raise failure

        with patch.object(type(tx), '_post_process', fail), self.assertLogs(LOGGER, 'ERROR') as logs:
            tx._liwan_post_process_now()
        self.assertEqual(len(logs.records), 1, 'one failure, one log line')
        line = '\n'.join(logs.output)
        self.assertIn(type(failure).__name__, line, 'the class name is what an operator can act on')
        self.assertNotIn(POST_PROCESSING_SECRET, line)

    @mute_logger(LOGGER)
    def test_a_reconciled_payment_keeps_a_retry_after_the_last_gateway_is_off(self):
        tx = self.checkout()
        cron = self.env.ref('payment.cron_post_process_payment_tx')
        tx.provider_id.write({'state': 'disabled', 'is_published': False})
        self.env.invalidate_all()
        self.assertFalse(cron.active)

        def failing(transactions):
            message = 'post-processing failed'
            raise RuntimeError(message)
        # A switched-off gateway keeps its journal, so the recording itself is made to fail here.
        self.patch(type(self.env['payment.transaction']), '_post_process', failing)
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual((tx.state, tx.is_post_processed), ('done', False))
        self.assertTrue(cron.active, 'the cron must stay on while a transaction waits for it')
        self.assertTrue(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]))

    def test_a_failed_query_leaves_the_checkout_and_logs_no_provider_data(self):
        tx = self.checkout()
        self.answer = ValidationError(PROVIDER_SECRET)
        with self.assertLogs(LOGGER, 'INFO') as logs:
            self.reconcile()
        self.assertEqual(tx.state, 'draft')
        self.assertEqual(len(logs.output), 1)
        self.assertIn(tx.reference, logs.output[0])
        self.assertNotIn(PROVIDER_SECRET, logs.output[0])

    def test_unanswered_checkouts_rotate_so_a_full_batch_never_starves_the_rest(self):
        checkouts = [self.checkout() for _ in range(RECONCILE_BATCH + 1)]
        self.answer = {}
        self.reconcile()
        self.assertEqual(len(self.queries), RECONCILE_BATCH)
        unasked = [tx for tx in checkouts if not tx.liwan_gateway_checked_at]
        self.assertEqual(len(unasked), 1)
        self.queries.clear()
        self.answer = self.paymob_answer(unasked[0])
        self.reconcile()
        self.assertEqual(self.queries[0], ('POST', INQUIRY, {'order_id': int(unasked[0].provider_reference)}))
        self.assertEqual(unasked[0].state, 'done')

    def test_a_declined_answer_is_left_to_the_webhook(self):
        tx = self.checkout()
        self.answer = self.paymob_answer(tx, success=False)
        self.reconcile()
        self.assertEqual((len(self.queries), tx.state), (1, 'draft'))

    def test_no_payment_at_paymob_yet_changes_nothing(self):
        tx = self.checkout()
        self.answer = {}
        self.reconcile()
        self.assertEqual((len(self.queries), tx.state), (1, 'draft'))

    def test_declined_checkout_capture_is_recovered_without_final_delivery(self):
        tx = self.checkout()
        tx._process('paymob', self.paymob_notification(tx, 11500, success=False))
        self.assertEqual(tx.state, 'error')
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual(len(self.queries), 1)
        self.assertEqual(tx.state, 'done')
        self.assertIn(tx.invoice_ids.payment_state, ('in_payment', 'paid'))
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)

    def test_overdue_pending_warns_and_later_capture_settles(self):
        young = self.checkout(aged=timedelta())
        # ``create_date`` is the test transaction's start, which a slow run leaves minutes behind the cron's clock:
        # place the young checkout on the wall clock so it stays under RECONCILE_AFTER.
        self.env.flush_all()
        self.env.cr.execute('UPDATE payment_transaction SET create_date = %s WHERE id = %s',
                            [fields.Datetime.now() - RECONCILE_AFTER + timedelta(minutes=1), young.id])
        self.env.invalidate_all()
        tx = self.checkout(aged=SETTLE_WINDOW + timedelta(minutes=1))
        tx._set_pending()
        self.answer = self.paymob_answer(tx, success=False)
        with self.assertLogs(LOGGER, 'WARNING') as logs:
            self.reconcile()
        self.assertEqual(len(self.queries), 1)
        self.assertEqual((young.state, tx.state), ('draft', 'pending'))
        self.assert_safe_warning(logs, tx)
        self.queries.clear()
        self.reconcile()
        self.assertEqual(self.queries, [])
        tx.liwan_gateway_checked_at = fields.Datetime.now() - timedelta(hours=1, minutes=1)
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual(len(self.queries), 1)
        self.assertEqual(tx.state, 'done')
        self.assertIn(tx.invoice_ids.payment_state, ('in_payment', 'paid'))
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)

    def test_old_backlog_does_not_starve_new_checkouts(self):
        overdue = [self.checkout(aged=SETTLE_WINDOW + timedelta(hours=1)) for _ in range(12)]
        recent = [self.checkout() for _ in range(45)]
        self.answer = {}
        with mute_logger(LOGGER):
            self.reconcile()
        self.assertEqual(len(self.queries), RECONCILE_BATCH)
        self.assertEqual(sum(bool(tx.liwan_gateway_checked_at) for tx in overdue), 10)
        self.assertEqual(sum(bool(tx.liwan_gateway_checked_at) for tx in recent), 40)
        checked = {tx.id: tx.liwan_gateway_checked_at for tx in overdue if tx.liwan_gateway_checked_at}
        self.queries.clear()
        with mute_logger(LOGGER):
            self.reconcile()
        self.assertEqual(sum(bool(tx.liwan_gateway_checked_at) for tx in overdue), 12)
        self.assertEqual(sum(bool(tx.liwan_gateway_checked_at) for tx in recent), 45)
        self.assertLessEqual(len(self.queries), RECONCILE_BATCH)
        for tx in overdue:
            if tx.id in checked:
                self.assertEqual(tx.liwan_gateway_checked_at, checked[tx.id])

    def test_inquiry_unknown_never_settles_or_closes(self):
        errors = []
        for status in (404, 400, 500):
            response = requests.Response()
            response.status_code = status
            errors.append(requests.HTTPError(PROVIDER_SECRET, response=response))
        unknowns = ('missing_pending', 'pending_response', 'declined_response', 'wrong type',
                    *errors, requests.Timeout(PROVIDER_SECRET), ValueError(PROVIDER_SECRET))
        for unknown in unknowns:
            with self.subTest(unknown=unknown):
                tx = self.checkout(aged=SETTLE_WINDOW + timedelta(minutes=1))
                tx._set_pending()
                if unknown == 'missing_pending':
                    self.answer = self.paymob_answer(tx)
                    del self.answer['pending']
                elif unknown in ('pending_response', 'declined_response'):
                    self.answer = self.paymob_answer(tx, success=False)
                    self.answer['pending'] = unknown == 'pending_response'
                else:
                    self.answer = unknown
                with self.assertLogs(LOGGER, 'WARNING') as logs:
                    self.reconcile()
                self.assertEqual(tx.state, 'pending')
                self.assertEqual(tx.invoice_ids.state, 'posted')
                self.assertNotIn(tx.invoice_ids.payment_state, ('in_payment', 'paid'))
                self.assertFalse(tx.payment_id)
                self.assert_safe_warning(logs, tx)
                tx.liwan_gateway_checked_at = fields.Datetime.now() - timedelta(hours=1, minutes=1)
                self.answer = self.paymob_answer(tx)
                self.reconcile()
                self.assertEqual(tx.state, 'done')
                self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)

    def test_inquiry_provider_log_redacts_all_response_shapes(self):
        tx = self.checkout()
        captured = self.paymob_answer(tx)
        captured['data'] = {'message': PROVIDER_SECRET, 'payer': 'payer@example.test'}
        missing_pending = dict(captured)
        del missing_pending['pending']
        declined = {**captured, 'success': False}
        pending = {**declined, 'pending': True}
        responses = [
            (200, captured), (200, declined), (200, pending), (200, missing_pending), (200, 'wrong type'),
            (404, {'detail': PROVIDER_SECRET}), (400, {'detail': PROVIDER_SECRET}),
            (500, {'detail': PROVIDER_SECRET}), (200, '{malformed ' + PROVIDER_SECRET),
            (None, None),
        ]
        provider_type = type(self.env['payment.provider'])
        for status, body in responses:
            with self.subTest(status=status, body=body):
                response = requests.Response()
                response.status_code = status or 200
                response.url = 'https://gateway.invalid/inquiry'
                response.reason = 'synthetic'
                response._content = (body if isinstance(body, str) and body.startswith('{malformed')
                                     else json.dumps(body)).encode()
                result = response if status else requests.Timeout(PROVIDER_SECRET)
                with patch.object(provider_type, '_send_api_request', self.real_send_api_request), \
                     patch.object(provider_type, '_paymob_fetch_access_token', return_value='synthetic_token_secret'), \
                     patch('requests.request', side_effect=result if isinstance(result, Exception) else None,
                           return_value=response), \
                     self.assertLogs('odoo.addons.payment.models.payment_provider', 'INFO') as logs:
                    try:
                        self.paymob._send_api_request('POST', INQUIRY, json={'order_id': 987654}, reference=tx.reference)
                    except (ValidationError, ValueError):
                        pass
                text = ' '.join(logs.output)
                for secret in (PROVIDER_SECRET, 'payer@example.test', 'synthetic_token_secret', '2346'):
                    self.assertNotIn(secret, text)
                self.assertNotIn(response.text, text)

    def test_a_rejected_inquiry_logs_no_payer_data_from_the_answer(self):
        """A failed inquiry answer carries the card and billing data: the provider log keeps none of it."""
        tx = self.checkout()
        answer = self.paymob_answer(tx, success=False)
        answer['source_data'] = {'pan': PAYER_CARD, 'sub_type': 'MasterCard', 'type': 'card'}
        answer['billing_data'] = {
            'email': PAYER_EMAIL, 'phone_number': PAYER_PHONE, 'first_name': PAYER_NAME, 'street': PAYER_NAME,
        }
        response = requests.Response()
        response.status_code = 500
        response.url = 'https://ksa.paymob.com/api/ecommerce/orders/transaction_inquiry'
        response.reason = 'synthetic'
        response._content = json.dumps(answer).encode()
        provider_type = type(self.env['payment.provider'])
        with patch.object(provider_type, '_send_api_request', self.real_send_api_request), \
             patch.object(provider_type, '_paymob_fetch_access_token', return_value='synthetic_token_secret'), \
             patch('requests.request', return_value=response), \
             self.assertLogs('odoo.addons.payment.models.payment_provider', 'INFO') as logs:
            with mute_logger(LOGGER):
                self.reconcile()
        text = '\n'.join(logs.output)
        self.assertTrue(
            any('Paymob API returned HTTP 500' in line for line in logs.output),
            'the stock response hook must be the one this answer reached',
        )
        for value in (PAYER_CARD, PAYER_EMAIL, PAYER_PHONE, PAYER_NAME, response.text):
            self.assertNotIn(value, text)
        self.assertIsNotNone(tx.liwan_gateway_checked_at, 'the inquiry must have been attempted')
        self.assertEqual(tx.state, 'draft')
        self.assertFalse(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]))

    def test_capture_mismatch_warns_without_posting(self):
        for field, value in (('amount_cents', 1), ('currency', 'USD')):
            with self.subTest(field=field):
                tx = self.checkout()
                self.answer = self.paymob_answer(tx)
                self.answer[field] = value
                with self.assertLogs(LOGGER, 'WARNING') as logs:
                    self.reconcile()
                self.assert_safe_warning(logs, tx)
                self.assertNotEqual(tx.state, 'done')
                self.assertFalse(tx.payment_id)
                self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 0)
                tx.provider_reference = False

    def test_a_checkout_the_webhook_already_settled_is_not_queried_and_a_replay_is_harmless(self):
        tx = self.checkout()
        tx._process('paymob', self.paymob_notification(tx, 11500))
        self.assertEqual(tx.state, 'done')
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual(self.queries, [])
        tx._liwan_reconcile_checkout()
        self.assertEqual(tx.state, 'done')

    def test_an_answer_for_another_order_is_not_processed(self):
        tx = self.checkout()
        for answer in (self.paymob_answer(tx, order='111'), self.paymob_answer(tx, reference='another-reference')):
            self.answer = answer
            with mute_logger(LOGGER):
                self.reconcile()
            self.assertEqual(tx.state, 'draft')

    def test_an_answer_with_another_amount_does_not_settle_the_checkout(self):
        tx = self.checkout()
        self.answer = self.paymob_answer(tx, amount_cents=100)
        with mute_logger('odoo.addons.payment.models.payment_transaction'):
            self.reconcile()
        self.assertNotEqual(tx.state, 'done')

    def test_foreign_company_order_or_reference_is_never_settled(self):
        company = self.env['res.company'].create(company_values('Foreign inquiry company'))
        provider = self.paymob.copy({'company_id': company.id})
        for mismatch in ('order', 'reference'):
            with self.subTest(mismatch=mismatch):
                tx = self.checkout()
                foreign = tx.copy({
                    'provider_id': provider.id, 'reference': tx.reference + '-foreign',
                    'provider_reference': '987655', 'invoice_ids': [Command.clear()],
                })
                self.assertNotEqual(tx.company_id, foreign.company_id)
                self.answer = self.paymob_answer(tx)
                if mismatch == 'order':
                    self.answer['order']['id'] = int(foreign.provider_reference)
                else:
                    self.answer['order']['merchant_order_id'] = foreign.reference
                with self.assertLogs(LOGGER, 'WARNING') as logs:
                    self.reconcile()
                self.assert_safe_warning(logs, tx)
                self.assertNotEqual(tx.state, 'done')
                self.assertNotEqual(foreign.state, 'done')
                self.assertFalse(tx.payment_id | foreign.payment_id)
                self.answer = self.paymob_answer(tx)
                self.reconcile()
                self.assertEqual(tx.state, 'done')
                self.assertNotEqual(foreign.state, 'done')
                self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)

    def test_late_capture_records_receipt_without_reopening_cancelled_order(self):
        order = self.online_order()
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        self.age(tx, SETTLE_WINDOW + timedelta(minutes=1))
        order._action_cancel()
        self.assertEqual(order.state, 'cancel')
        self.answer = self.paymob_answer(tx)
        self.reconcile()
        self.assertEqual((order.state, tx.state), ('cancel', 'done'))
        self.assertTrue(tx.is_post_processed)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)
        self.assertEqual(order.liwan_refund_due_amount, 115.0)
        self.assertFalse(tx.child_transaction_ids.filtered(lambda child: child.operation == 'refund'))

    def test_replacement_keeps_predecessor_and_both_captures_are_recorded(self):
        order = self.online_order()
        predecessor = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        self.age(predecessor, RECONCILE_AFTER + timedelta(minutes=2))
        predecessor._process('paymob', self.paymob_notification(predecessor, 11500, success=False))
        reference = predecessor.provider_reference
        replacement = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        replacement.provider_reference = '987655'
        self.age(replacement, RECONCILE_AFTER + timedelta(minutes=1))
        self.assertEqual((predecessor.state, predecessor.provider_reference), ('error', reference))
        self.answer = self.paymob_answer(predecessor)
        self.reconcile()
        self.assertIn(('POST', INQUIRY, {'order_id': int(reference)}), self.queries)
        self.assertEqual(predecessor.state, 'done')
        self.answer = self.paymob_answer(replacement, order='987655')
        self.reconcile()
        self.assertEqual(replacement.state, 'done')
        for tx in (predecessor, replacement):
            self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)
        self.assertEqual(order.liwan_refund_due_amount, 115.0)
        self.assertFalse((predecessor | replacement).child_transaction_ids.filtered(lambda child: child.operation == 'refund'))

    def test_an_unanswered_gateway_checkout_holds_its_order_for_two_hours(self):
        order = self.online_order()
        order.liwan_payment_deadline = fields.Datetime.now() - timedelta(minutes=1)
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        self.age(tx, AWAIT_GATEWAY - timedelta(minutes=1))
        self.expire()
        self.assertEqual(order.state, 'draft')
        self.age(tx, AWAIT_GATEWAY + timedelta(minutes=1))
        self.expire()
        self.assertEqual(order.state, 'cancel')


@tagged('post_install', '-at_install', 'liwan')
class TestPaymobCommittedCursors(TransactionCase):
    """Use real cursors, not the HTTP harness's shared TestCursor: what these runs commit must stay committed."""

    def committed_checkout(self):
        """Commit a Paymob checkout the reconciliation cron finds, and return what another cursor needs."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        if not os.environ.get(KEYS_ENV):
            key = base64.urlsafe_b64encode(os.urandom(32)).decode()
            self.enterContext(patch.dict(os.environ, {KEYS_ENV: f'k1:{key}', KEY_ID_ENV: 'k1'}))
        company_id = self.env.ref('base.main_company').id
        context = {'allowed_company_ids': [company_id]}
        label = f'Paymob committed {uuid4().hex}'
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            journal = env['account.journal'].search([('company_id', '=', company_id), ('type', '=', 'bank')], limit=1)
            self.assertTrue(journal.default_account_id, 'the scratch company needs its existing bank journal')
            provider = env['payment.provider'].create({
                'name': label, 'code': 'paymob', 'company_id': company_id,
                'paymob_hmac_key': PAYMOB_CREDENTIALS['paymob_hmac_key'],
            })
            method_line = env['account.payment.method.line'].create({
                'name': label, 'payment_provider_id': provider.id, 'journal_id': journal.id,
                'payment_method_id': provider._get_provider_payment_method('paymob').id,
                'payment_account_id': journal.default_account_id.id,
            })
            partner = env['res.partner'].create({'name': label, 'company_id': company_id})
            tx = env['payment.transaction'].create({
                'provider_id': provider.id, 'payment_method_id': env.ref('payment.payment_method_card').id,
                'reference': label, 'amount': 115, 'currency_id': env.ref('base.SAR').id,
                'partner_id': partner.id, 'operation': 'online_redirect',
            })
            tx.provider_reference = str(tx.id)
            # Older than RECONCILE_AFTER, so the next cron run must ask the gateway about it.
            age = RECONCILE_AFTER + timedelta(minutes=1)
            cursor.execute(
                'UPDATE payment_transaction SET create_date = create_date - %s, last_state_change = last_state_change - %s'
                ' WHERE id = %s',
                [age, age, tx.id],
            )
            env.invalidate_all()
            checkout = SimpleNamespace(
                context=context,
                tx_id=tx.id,
                provider_id=provider.id,
                method_line_id=method_line.id,
                partner_id=partner.id,
                answer=TestPaymobReconciliation.paymob_answer(tx, order=tx.provider_reference),
            )
            cursor.commit()
        return checkout

    def discard(self, checkout):
        """Remove the committed rows, so no other test in this database reconciles them."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, checkout.context)
            payments = env['account.payment'].search([('payment_transaction_id', '=', checkout.tx_id)])
            moves = payments.move_id
            # ``account.payment.unlink`` drafts its entry first and a posted entry refuses that; the payment
            # rows go first and the entries they leave behind are removed below.
            Model.unlink(payments)
            Model.unlink(env['account.partial.reconcile'].search([
                '|', ('debit_move_id.move_id', 'in', moves.ids), ('credit_move_id.move_id', 'in', moves.ids),
            ]))
            moves.with_context(force_delete=True).unlink()
            env['payment.transaction'].browse(checkout.tx_id).exists().unlink()
            env['account.payment.method.line'].browse(checkout.method_line_id).exists().unlink()
            env['payment.provider'].browse(checkout.provider_id).exists().unlink()
            env['res.partner'].browse(checkout.partner_id).exists().unlink()
            cursor.commit()

    def test_concurrent_inquiry_and_signed_webhook_record_one_ledger_payment(self):
        checkout = self.committed_checkout()
        answer = checkout.answer
        normalized = PaymobController._normalize_response(answer, None)
        signature = PaymobController._compute_signature(normalized, PAYMOB_CREDENTIALS['paymob_hmac_key'])

        try:
            with self.registry.cursor() as webhook_cursor, self.registry.cursor() as inquiry_cursor:
                processed = Collector()
                webhook_env = api.Environment(webhook_cursor, SUPERUSER_ID, {**checkout.context, PROCESSED: processed})
                inquiry_env = api.Environment(inquiry_cursor, SUPERUSER_ID, checkout.context)
                webhook_tx = webhook_env['payment.transaction'].browse(checkout.tx_id)
                inquiry_tx = inquiry_env['payment.transaction'].browse(checkout.tx_id)
                self.assertEqual((webhook_tx.state, inquiry_tx.state), ('draft', 'draft'))
                self.assertIsNone(inquiry_tx._liwan_apply_inquiry(inquiry_tx._liwan_checkout_identity(), answer))
                self.assertEqual((inquiry_tx.state, inquiry_tx.is_post_processed), ('done', True))
                inquiry_cursor.commit()

                request = SimpleNamespace(env=webhook_env, get_json_data=lambda: {'obj': answer})
                with patch.object(paymob_controller, 'request', request):
                    controller = PaymobController()
                    with self.assertLogs('odoo.sql_db', 'ERROR'), self.assertRaises(SerializationFailure):
                        controller.paymob_webhook(hmac=signature)
                    self.assertFalse(processed.items, 'the stale delivery must not be acknowledged as a second capture')
                    webhook_cursor.rollback()
                    replay = controller.paymob_webhook(hmac=signature)
                    self.assertEqual((replay.status_code, replay.get_data()), (200, b''))
                    GatewayCallbackController._post_process(processed.items)
                    self.assertFalse(processed.items, 'the retried delivery must be an idempotent replay')
                    webhook_cursor.commit()

            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, checkout.context)
                tx = env['payment.transaction'].browse(checkout.tx_id)
                self.assertEqual((tx.state, tx.is_post_processed), ('done', True))
                payments = env['account.payment'].search([('payment_transaction_id', '=', checkout.tx_id)])
                self.assertEqual(len(payments), 1)
                self.assertEqual(payments, tx.payment_id)
                self.assertEqual(payments.move_id.state, 'posted')
        finally:
            self.discard(checkout)

    def test_the_cron_commits_the_stamp_and_releases_the_lock_before_the_request(self):
        """The real ``_commit_progress`` runs: the check time is committed and the row is free while we ask."""
        checkout = self.committed_checkout()
        provider_type = type(self.env['payment.provider'])
        seen = []

        def send_api_request(provider, method, endpoint, **kwargs):
            with self.registry.cursor() as probe:
                env = api.Environment(probe, SUPERUSER_ID, checkout.context)
                tx = env['payment.transaction'].browse(checkout.tx_id)
                stamp = tx.liwan_gateway_checked_at
                # ``FOR UPDATE`` refuses a row another transaction holds with ``FOR NO KEY UPDATE``.
                locked = tx.try_lock_for_update().ids
                probe.rollback()  # Never keep the probe's lock: the settlement below must take it.
            seen.append((method, endpoint, kwargs.get('json'), stamp, locked))
            return checkout.answer

        try:
            with patch.object(provider_type, '_send_api_request', send_api_request):
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, checkout.context)
                    env['payment.transaction']._liwan_cron_reconcile_checkouts()
                    cursor.commit()
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, checkout.context)
                tx = env['payment.transaction'].browse(checkout.tx_id)
                settled = (tx.state, tx.is_post_processed, tx.liwan_gateway_checked_at)
                payments = env['account.payment'].search_count([('payment_transaction_id', '=', checkout.tx_id)])
        finally:
            self.discard(checkout)
        self.assertEqual(len(seen), 1, 'the cron must ask the gateway about this checkout once')
        method, endpoint, payload, stamp, locked = seen[0]
        self.assertEqual((method, endpoint, payload), ('POST', INQUIRY, {'order_id': checkout.tx_id}))
        self.assertIsNotNone(stamp, 'the check time must be committed before the provider request')
        self.assertEqual(locked, [checkout.tx_id], 'the checkout row must be free while the request runs')
        self.assertEqual(settled, ('done', True, stamp))
        self.assertEqual(payments, 1, 'the recovered capture must be recorded once')
