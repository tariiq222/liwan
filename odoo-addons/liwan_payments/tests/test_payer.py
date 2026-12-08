# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from unittest.mock import patch

import requests

from odoo import Command
from odoo.tests import tagged

from .common import LiwanPayerCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

INVOICE_KEYS = {
    'id', 'merchant', 'company_contact', 'company_vat', 'company_registry', 'number', 'due_date',
    'currency', 'amount_untaxed', 'amount_tax', 'amount_total', 'tax_applies', 'amount_due', 'amount_paid',
    'status', 'receipt', 'last_attempt_failed', 'options',
}
OPTION_KEYS = {'provider_id', 'provider', 'method_id', 'method', 'method_name'}
CHECKOUT = 'https://ksa.paymob.com/unifiedcheckout/'
PROVIDER_LOGGER = 'odoo.addons.payment.models.payment_provider'
CLIENT_SECRET = 'cs_synthetic_client_secret_never_logged'
# Values no log line of a checkout start may repeat: the payer's own details and the client secret
# the gateway answers with. Each is distinctive so a leaked one is named without being printed.
PAYER_DATA = ('Zayn', 'Qadir', 'zayn.payer@example.test', '+966501112233', '77 Confidential Street')


@tagged('post_install', '-at_install', 'liwan')
class TestPayer(LiwanPayerCase):
    """The anonymous payer: no session, one token per invoice, every value from the server."""

    def stub_checkout(self, fail=False):
        """Replace the Paymob intention call (network) with a checkout page, or with a refusal."""
        Transaction = type(self.env['payment.transaction'])
        original = Transaction._get_specific_rendering_values

        def rendering(tx, processing_values):
            if tx.provider_code != 'paymob':
                return original(tx, processing_values)
            if fail:
                tx._set_error('Paymob refused the intention')
                return {}
            tx.provider_reference = '987654'
            return {'api_url': CHECKOUT, 'url_params': {'publicKey': 'pk_test', 'clientSecret': 'cs_test'}}
        self.patch(Transaction, '_get_specific_rendering_values', rendering)

    def start(self, invoice=None, **overrides):
        invoice = invoice or self.invoice
        body = {'access_token': invoice.access_token, 'provider_id': self.paymob.id, 'payment_method_id': self.card.id}
        return self.api('POST', self.start_url(invoice), json={**body, **overrides})

    def test_starting_a_payment_in_a_read_only_branch_is_refused_cleanly(self):
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'pay-start-ro', 'company_id': self.invoice.company_id.id, 'operation_id': 'op-pay', 'read_only': True,
        })
        self.assertEqual(self.api('GET', self.summary_url()).status_code, 200)
        response = self.start()
        self.assertEqual((response.status_code, response.json()['code']), (403, 'branch_read_only'), response.text)
        self.assertIn('للقراءة فقط', response.json()['message'])

    def test_the_summary_shows_the_invoice_and_its_payment_options_only(self):
        response = self.api('GET', self.summary_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        body = response.json()
        self.assertEqual(set(body), INVOICE_KEYS)
        self.assertEqual(body['tax_applies'], bool(self.invoice.amount_tax))
        self.assertEqual(
            (body['status'], body['currency'], body['amount_due'], body['number']),
            ('payable', 'SAR', 115.0, self.invoice.name),
        )
        self.assertNotIn(self.customer.name, response.text)
        option = next(row for row in body['options'] if row['provider_id'] == self.paymob.id)
        self.assertEqual(set(option), OPTION_KEYS)
        self.assertEqual(option['method_id'], self.card.id)

    def test_every_token_failure_is_the_same_404(self):
        bill = self.customer_invoice(move_type='out_refund')
        bill._portal_ensure_token()
        draft = self.customer_invoice(post=False)
        draft._portal_ensure_token()
        responses = [
            self.api('GET', self.summary_url(draft)),
            self.api('GET', self.summary_url(token='wrong-token')),
            self.api('GET', f'/api/v1/public/payments/invoices/{self.invoice.id}'),
            self.api('GET', f'/api/v1/public/payments/invoices/{self.invoice.id + 100000}?access_token=x'),
            self.api('GET', self.summary_url(bill)),
            self.api('GET', self.summary_url(token='x' * 200)),
            self.start(access_token='wrong-token'),
            self.api('GET', self.summary_url(token='أ')),
            self.start(access_token='أ'),
        ]
        for response in responses:
            self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        self.assertEqual(len({response.json()['message'] for response in responses}), 1)

    def test_starting_a_payment_builds_the_transaction_from_the_invoice(self):
        self.stub_checkout()
        response = self.start()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'redirect': {
            'method': 'get', 'url': CHECKOUT, 'fields': {'publicKey': 'pk_test', 'clientSecret': 'cs_test'},
        }})
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        tx = self.invoice.transaction_ids
        self.assertEqual(len(tx), 1)
        self.assertEqual(
            (tx.amount, tx.currency_id.name, tx.partner_id, tx.provider_id, tx.payment_method_id),
            (115.0, 'SAR', self.customer, self.paymob, self.card),
        )

    def test_the_checkout_start_logs_no_payer_data_or_client_secret(self):
        """The real intention call runs; only the transport is replaced, so stock's logging is exercised."""
        self.customer.write({
            'name': 'Zayn Qadir', 'email': 'zayn.payer@example.test', 'phone': '+966501112233',
            'street': '77 Confidential Street', 'country_id': self.env.ref('base.sa').id,
        })
        intention = requests.Response()
        intention.status_code = 200
        intention.url = 'https://ksa.paymob.com/v1/intention/'
        intention.reason = 'OK'
        intention._content = json.dumps({'intention_order_id': 987654, 'client_secret': CLIENT_SECRET}).encode()
        target = 'odoo.addons.payment.models.payment_provider.requests.request'
        with patch(target, return_value=intention), self.assertLogs(PROVIDER_LOGGER, 'INFO') as logs:
            response = self.start()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(CLIENT_SECRET, response.json()['redirect']['fields'].values(),
                      'the start route must really create the intention for this test to prove anything')
        text = '\n'.join(logs.output)
        for value in (*PAYER_DATA, CLIENT_SECRET):
            self.assertNotIn(value, text)

    def test_one_invoice_never_has_two_open_checkouts(self):
        self.stub_checkout()
        self.assertEqual(self.start().status_code, 200)
        again = self.start()
        self.assertEqual((again.status_code, again.json()['code']), (409, 'payment_in_progress'))
        self.assertEqual(len(self.invoice.transaction_ids), 1)
        # A checkout abandoned longer ago than the open window no longer blocks a new one.
        self.env.cr.execute(
            "UPDATE payment_transaction SET create_date = (now() at time zone 'UTC') - interval '16 minutes' WHERE id = %s",
            [self.invoice.transaction_ids.id],
        )
        self.env.invalidate_all()
        self.assertEqual(self.start().status_code, 200)
        self.assertEqual(len(self.invoice.transaction_ids), 2)

    def test_the_payer_cannot_choose_the_amount_or_an_unoffered_method(self):
        self.stub_checkout()
        for field in ('amount', 'partner_id', 'currency_id', 'flow', 'landing_route'):
            with self.subTest(field=field):
                response = self.start(**{field: 1})
                self.assertEqual((response.status_code, response.json()['code']), (422, 'unknown_field'))
        other_method = self.env['payment.method'].with_context(active_test=False).search(
            [('id', '!=', self.card.id)], limit=1,
        )
        refused = self.start(payment_method_id=other_method.id)
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'payment_unavailable'))
        self.assertFalse(self.invoice.transaction_ids)

    def test_malformed_start_fields_are_refused_as_invalid(self):
        token = self.invoice.access_token
        responses = [
            self.api('POST', self.start_url(), json={'access_token': token, 'self': 1}),
            self.api('POST', self.start_url(), json={'access_token': token, '\ud800': 1}),
            self.start(provider_id='9' * 5000),
            self.start(payment_method_id='9' * 5000),
        ]
        self.assertEqual([response.status_code for response in responses], [422] * len(responses))
        self.assertFalse(self.invoice.transaction_ids)

    def test_a_gateway_that_refuses_to_start_answers_payment_unavailable(self):
        self.stub_checkout(fail=True)
        response = self.start()
        self.assertEqual((response.status_code, response.json()['code']), (422, 'payment_unavailable'))

    def test_a_cancelled_invoice_owes_nothing(self):
        before = self.api('GET', self.summary_url()).json()
        self.assertGreater(before['amount_due'], 0)
        self.invoice.button_draft()
        self.invoice.button_cancel()
        summary = self.api('GET', self.summary_url()).json()
        self.assertEqual((summary['status'], summary['options'], summary['amount_due'], summary['amount_paid']), ('not_payable', [], 0.0, 0.0))
        self.assertEqual(summary['amount_total'], before['amount_total'])

    def test_a_paid_invoice_is_not_payable_again(self):
        self.invoice.payment_state = 'paid'
        summary = self.api('GET', self.summary_url()).json()
        self.assertEqual(
            (summary['status'], summary['options'], summary['amount_paid'], summary['receipt'], summary['last_attempt_failed']),
            ('paid', [], 115.0, None, False),
        )
        refused = self.start()
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'not_payable'))

    def test_company_identity_receipt_and_last_attempt_failed(self):
        self.env.company.write({'phone': '+966114445555', 'email': 'billing@liwan.test', 'vat': '300000000000003', 'company_registry': '1010999999'})
        initial = self.api('GET', self.summary_url()).json()
        self.assertEqual(initial['company_contact'], {'phone': '+966114445555', 'email': 'billing@liwan.test'})
        self.assertEqual((initial['company_vat'], initial['company_registry']), ('300000000000003', '1010999999'))
        self.assertEqual(initial['amount_paid'], 0.0)
        self.assertIsNone(initial['receipt'])
        self.assertFalse(initial['last_attempt_failed'])
        # A declined attempt sets last_attempt_failed and does not block a fresh retry.
        failed = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)])
        failed._set_error('Declined')
        after_fail = self.api('GET', self.summary_url()).json()
        self.assertEqual((after_fail['status'], after_fail['last_attempt_failed'], after_fail['receipt']), ('payable', True, None))
        # Starting a fresh checkout clears last_attempt_failed while the new attempt is open.
        self.stub_checkout()
        self.assertEqual(self.start().status_code, 200)
        while_open = self.api('GET', self.summary_url()).json()
        self.assertEqual((while_open['status'], while_open['last_attempt_failed']), ('payable', False))
        # Settling the attempt returns the receipt and clears last_attempt_failed.
        retry = (self.invoice.transaction_ids - failed)[:1]
        retry._set_done()
        retry._post_process()
        paid = self.api('GET', self.summary_url()).json()
        self.assertEqual((paid['status'], paid['amount_paid'], paid['last_attempt_failed']), ('paid', 115.0, False))
        self.assertEqual(
            (paid['receipt']['reference'], paid['receipt']['method'], paid['receipt']['method_name'], paid['receipt']['amount']),
            (retry.reference, self.card.code, retry.payment_method_id.name, 115.0),
        )
        self.assertTrue(paid['receipt']['paid_at'].endswith('Z'))

    def test_multi_transaction_invoice_reports_full_amount_paid_and_stable_method_code(self):
        invoice = self.customer_invoice(amount=1000.0)
        invoice._portal_ensure_token()
        self.card.sudo().write({'name': 'بطاقة ائتمانية'})
        first = self.paymob_transaction(400.0, invoice_ids=[Command.set(invoice.ids)])
        first._set_done()
        first._post_process()
        partial = self.api('GET', self.summary_url(invoice)).json()
        self.assertEqual(
            (partial['status'], partial['amount_due'], partial['amount_paid'], partial['receipt']),
            ('payable', 600.0, 400.0, None),
        )
        second = self.paymob_transaction(600.0, invoice_ids=[Command.set(invoice.ids)])
        second._set_done()
        second._post_process()
        settled = self.api('GET', self.summary_url(invoice)).json()
        self.assertEqual((settled['status'], settled['amount_due'], settled['amount_paid']), ('paid', 0.0, 1000.0))
        self.assertEqual(
            (settled['receipt']['reference'], settled['receipt']['method'], settled['receipt']['method_name'], settled['receipt']['amount']),
            (second.reference, 'card', 'بطاقة ائتمانية', 600.0),
        )

    def test_a_gateway_in_test_mode_is_never_offered_to_a_customer(self):
        self.paymob.sudo().write({'state': 'test', 'is_published': False})
        summary = self.api('GET', self.summary_url()).json()
        self.assertEqual((summary['status'], summary['options']), ('payable', []))
        refused = self.start()
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'payment_unavailable'))
        self.assertFalse(self.invoice.transaction_ids)

    def test_a_closed_feature_refuses_the_payer_routes(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.assertEqual(self.api('GET', self.summary_url()).status_code, 403)
        self.assertEqual(self.start().status_code, 403)
