# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Paymob capture safety guard: auth-only, voided, refunded and ambiguous payloads never mark a transaction done."""
import json
from datetime import timedelta
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .common import PAYMOB_CREDENTIALS, LiwanOrderCase
from odoo.addons.liwan_payments.models.payer_service import RECONCILE_AFTER
from odoo.addons.payment_paymob.controllers.main import PaymobController

HOOK = '/api/v1/public/payments/hooks/paymob/%s'


@tagged('post_install', '-at_install', 'liwan')
class TestPaymobCaptureGuard(LiwanOrderCase):

    def _webhook_payload(self, tx, amount_cents=11500, **overrides):
        obj = {
            'id': 555001, 'amount_cents': amount_cents, 'created_at': '2026-10-28T10:00:00', 'currency': 'SAR',
            'error_occured': False, 'has_parent_transaction': False, 'integration_id': 1, 'is_3d_secure': True,
            'is_auth': False, 'is_capture': False, 'is_refunded': False, 'is_standalone_payment': True,
            'is_voided': False, 'owner': 1, 'pending': False, 'success': True,
            'order': {'id': int(tx.provider_reference), 'merchant_order_id': tx.reference},
            'source_data': {'pan': '2346', 'sub_type': 'MasterCard', 'type': 'card'},
            'data': {'message': 'Approved'},
            **overrides,
        }
        return {'type': 'TRANSACTION', 'obj': obj}

    def _sign(self, payload):
        normalized = PaymobController._normalize_response(payload['obj'], None)
        return PaymobController._compute_signature(normalized, PAYMOB_CREDENTIALS['paymob_hmac_key'])

    def _post_webhook(self, payload):
        return self.url_open(
            f'{HOOK % "webhook"}?hmac={self._sign(payload)}',
            data=json.dumps(payload),
            headers={'Content-Type': 'application/json'},
        )

    def test_relay_rejects_auth_only_voided_refunded_and_ambiguous_success(self):
        cases = [
            ('auth_only', {'is_auth': True, 'is_capture': False, 'is_standalone_payment': False}, 'pending'),
            ('voided', {'is_voided': True, 'is_standalone_payment': True}, 'error'),
            ('refunded', {'is_refunded': True, 'is_standalone_payment': True}, 'error'),
            ('neither_capture_nor_standalone', {'is_auth': False, 'is_capture': False, 'is_standalone_payment': False}, 'error'),
        ]
        for label, flags, expected_state in cases:
            with self.subTest(case=label):
                order = self.online_order()
                tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
                payload = self._webhook_payload(tx, **flags)
                response = self._post_webhook(payload)
                self.assertEqual(response.status_code, 200, response.text)
                self.env.invalidate_all()
                self.assertEqual(tx.state, expected_state)
                self.assertNotEqual(tx.state, 'done')

    def test_relay_accepts_standalone_sale_and_explicit_capture_after_auth(self):
        order = self.online_order()
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
        # First an auth-only notification leaves tx pending (never done; Paymob does not support manual capture).
        auth_payload = self._webhook_payload(tx, is_auth=True, is_capture=False, is_standalone_payment=False)
        self.assertEqual(self._post_webhook(auth_payload).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(tx.state, 'pending')
        self.assertNotEqual(tx.state, 'done')
        # Subsequent explicit capture marks tx done.
        capture_payload = self._webhook_payload(tx, is_auth=False, is_capture=True, is_standalone_payment=False)
        self.assertEqual(self._post_webhook(capture_payload).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(tx.state, 'done')

        # Standalone sale with is_capture=False still settles to done.
        order2 = self.online_order()
        tx2 = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order2.ids)])
        standalone_payload = self._webhook_payload(tx2, is_auth=False, is_capture=False, is_standalone_payment=True)
        self.assertEqual(self._post_webhook(standalone_payload).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(tx2.state, 'done')

    def test_inquiry_rejects_auth_only_voided_refunded_ambiguous_and_malformed_flags(self):
        cases = [
            ('auth_only', {'is_auth': True, 'is_capture': False, 'is_standalone_payment': False}, 'not_captured'),
            ('voided', {'is_voided': True, 'is_standalone_payment': True}, 'not_captured'),
            ('refunded', {'is_refunded': True, 'is_standalone_payment': True}, 'not_captured'),
            ('neither_capture_nor_standalone', {'is_auth': False, 'is_capture': False, 'is_standalone_payment': False}, 'not_captured'),
            ('malformed_flag', {'is_auth': 'false'}, 'invalid_response'),
        ]
        for label, flags, expected_reason in cases:
            with self.subTest(case=label):
                order = self.online_order()
                tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
                self.age(tx, RECONCILE_AFTER + timedelta(minutes=1))
                answer = self._webhook_payload(tx, **flags)['obj']
                self.assertEqual(tx._liwan_paymob_capture_rejection(answer), expected_reason)
                identity = tx._liwan_paymob_identity()
                self.assertEqual(tx._liwan_apply_paymob_inquiry(identity, answer), expected_reason)
                self.assertNotEqual(tx.state, 'done')

    def test_inquiry_accepts_standalone_sale_and_explicit_capture(self):
        for label, flags in (
            ('standalone', {'is_auth': False, 'is_capture': False, 'is_standalone_payment': True}),
            ('explicit_capture', {'is_auth': False, 'is_capture': True, 'is_standalone_payment': False}),
        ):
            with self.subTest(case=label):
                order = self.online_order()
                tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)])
                answer = self._webhook_payload(tx, **flags)['obj']
                self.assertIsNone(tx._liwan_paymob_capture_rejection(answer))
                with patch.object(type(tx), '_liwan_post_process_now'):
                    self.assertIsNone(tx._liwan_apply_paymob_inquiry(tx._liwan_paymob_identity(), answer))
                self.assertEqual(tx.state, 'done')
