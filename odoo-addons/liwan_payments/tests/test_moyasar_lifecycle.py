# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from odoo import Command, fields
from odoo.tests import tagged

from .common import LiwanPayerCase
from .test_moyasar import (
    HOOK,
    WEBHOOK_SECRET,
    MoyasarFixture,
    Response,
    moyasar_payment,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

TRANSPORT = 'odoo.addons.payment.models.payment_provider.requests.request'


@tagged('post_install', '-at_install', 'liwan')
class TestMoyasarLifecycleCallbacks(MoyasarFixture, LiwanPayerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_moyasar()
        journal = cls.moyasar.journal_id
        journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.payment_provider_id == cls.moyasar,
        ).payment_account_id = journal.default_account_id

    def setUp(self):
        super().setUp()
        self.tx = self.moyasar_transaction(invoice_ids=[Command.set(self.invoice.ids)])
        self.notification = {
            'id': 'evt_lifecycle', 'type': 'payment_paid', 'live': True,
            'secret_token': WEBHOOK_SECRET, 'data': moyasar_payment(),
        }

    def set_policy(self, **values):
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)

    def post_notification(self, **query):
        return self.url_open(HOOK % 'webhook' + ('?' + urlencode(query) if query else ''),
                             data=json.dumps(self.notification), headers={'Content-Type': 'application/json'})

    def assert_settles_once(self, **policy):
        self.set_policy(**policy)
        body = self.moyasar_invoice(self.tx, [moyasar_payment()])
        with patch(TRANSPORT, side_effect=lambda method, url, **kw: Response(url, body)) as transport:
            for _replay in range(2):
                response = self.post_notification()
                self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(transport.called)
            for call in transport.call_args_list:
                self.assertEqual(call.args, ('GET', f'https://api.moyasar.com/v1/invoices/{self.tx.provider_reference}'))
        self.env.invalidate_all()
        self.assertEqual((self.tx.state, self.tx.is_post_processed), ('done', True))
        payments = self.env['account.payment'].search([('payment_transaction_id', '=', self.tx.id)])
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments.move_id.state, 'posted')

    def test_verified_webhook_settles_after_nonpayment_suspension(self):
        self.assert_settles_once(status='suspended', suspension_reason='non_payment')

    def test_verified_webhook_settles_after_expiry(self):
        self.assert_settles_once(valid_until=fields.Date.today() - timedelta(days=1))

    def test_demo_webhook_cannot_fetch_even_with_a_valid_secret(self):
        self.set_commercial_mode('saas')
        self.set_policy(is_demo=True, status='suspended', suspension_reason='non_payment')
        with patch(TRANSPORT) as transport:
            response = self.post_notification()
            self.assertEqual(response.status_code, 503)
            transport.assert_not_called()
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_untrusted_return_and_invalid_webhook_cannot_lift_the_transport_guard(self):
        self.set_policy(status='suspended', suspension_reason='non_payment')
        with patch(TRANSPORT) as transport:
            query = urlencode({'reference': self.tx.reference, 'id': moyasar_payment()['id'],
                               'liwan_moyasar_verified_webhook': 'true', 'verified_webhook': 'true'})
            self.assertEqual(self.url_open(HOOK % 'return' + '?' + query).status_code, 204)
            self.notification['secret_token'] = 'wrong'
            self.assertEqual(self.post_notification(verified_webhook='true').status_code, 403)
            transport.assert_not_called()
        self.env.invalidate_all()
        self.assertEqual(self.tx.state, 'draft')

    def test_verified_webhook_cannot_fetch_another_invoice_or_create_a_payment(self):
        self.set_policy(status='suspended', suspension_reason='non_payment')
        for method, endpoint in (('GET', '/invoices/another'), ('POST', '/payments')):
            def another_call(tx, payment_id=None):
                return tx.provider_id._send_api_request(method, endpoint)
            with (self.subTest(method=method), patch(TRANSPORT) as transport,
                  patch.object(type(self.tx), '_liwan_moyasar_fetch_and_settle', another_call)):
                self.assertEqual(self.post_notification().status_code, 503)
                transport.assert_not_called()
