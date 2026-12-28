# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LiwanPayerCase
from .test_payment_providers import FakeResponse, paymob_gateway
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.models.card_setup_service import CardSetupRefused
from odoo.addons.liwan_payments.models.payer_service import RECONCILE_AFTER
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

TRANSPORT = 'odoo.addons.payment.models.payment_provider.requests.request'


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentsOutwardGuard(LiwanPayerCase):
    """An outward-disabled tenant cannot buy a gateway call, even through private services."""

    def make_demo(self):
        self.set_commercial_mode('saas')
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'is_demo': True, 'demo_expires_at': fields.Datetime.now() + timedelta(hours=24),
        })

    def test_demo_refuses_both_gateway_transports_before_any_request(self):
        moyasar = self.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', self.env.company.id),
        ], limit=1)
        self.assertTrue(moyasar)
        self.make_demo()
        with patch(TRANSPORT, side_effect=paymob_gateway) as transport:
            for provider in (self.paymob, moyasar):
                with self.subTest(provider=provider.code), self.assertRaises(UserError):
                    provider._send_api_request('GET', '/invoices')
            transport.assert_not_called()

    def test_nonactive_tenant_refuses_a_direct_gateway_request(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        for values in (
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
            {'status': 'suspended', 'suspension_reason': 'vendor'},
            {'status': 'active', 'suspension_reason': False, 'valid_until': fields.Date.today() - timedelta(days=1)},
        ):
            with self.subTest(values=values), self.env.cr.savepoint():
                profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)
                with patch(TRANSPORT, side_effect=paymob_gateway) as transport:
                    with self.assertRaises(UserError):
                        self.paymob._send_api_request('GET', '/invoices')
                    transport.assert_not_called()

    def test_demo_refuses_sync_before_calling_the_gateway_action(self):
        self.make_demo()
        with patch.object(type(self.paymob), 'action_sync_paymob_payment_methods') as sync:
            with self.assertRaises(UserError):
                self.paymob._liwan_payments_sync()
            sync.assert_not_called()

    def test_demo_has_no_payer_options(self):
        self.make_demo()
        payer = self.env['liwan.payments.payer']
        self.assertEqual(payer._liwan_options(self.invoice), [])

    def test_demo_direct_start_is_forbidden_before_a_transaction_or_request(self):
        self.make_demo()
        payer = self.env['liwan.payments.payer']
        before = self.env['payment.transaction'].search_count([])
        response = FakeResponse('https://gateway.invalid', {
            'intention_order_id': 987654, 'client_secret': 'synthetic_checkout_secret',
        })
        with patch(TRANSPORT, return_value=response) as transport:
            with self.assertRaises(LiwanAccessRule) as refusal:
                payer._liwan_start(self.invoice, self.paymob.id, self.card.id)
            self.assertEqual((refusal.exception.status, refusal.exception.code), (403, 'demo_external_disabled'))
            transport.assert_not_called()
        self.assertEqual(self.env['payment.transaction'].search_count([]), before)

    def test_demo_cannot_begin_a_browser_card_setup(self):
        moyasar = self.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', self.env.company.id),
        ], limit=1)
        moyasar.write({
            'state': 'enabled', 'moyasar_publishable_key': 'pk_live_guard', 'moyasar_secret_key': 'sk_live_guard',
        })
        setup = self.env['liwan.payments.card.setup']
        self.assertIn(moyasar, setup._liwan_providers(self.invoice))
        self.make_demo()
        self.assertFalse(setup._liwan_providers(self.invoice))
        with self.assertRaises(CardSetupRefused):
            setup._liwan_begin(self.invoice, moyasar.id, True)

    def test_demo_reconcile_leaves_the_checkout_unqueried(self):
        tx = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)])
        self.age(tx, RECONCILE_AFTER + timedelta(minutes=1))
        self.make_demo()
        with (
            patch.object(type(tx), '_liwan_gateway_inquiry', return_value={}) as inquiry,
            patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=0),
        ):
            self.assertFalse(tx._liwan_reconcile_checkout())
            self.env['payment.transaction']._liwan_cron_reconcile_checkouts()
            inquiry.assert_not_called()
        self.assertFalse(tx.liwan_gateway_checked_at)
        self.assertEqual(tx.state, 'draft')

    def test_demo_card_charge_cron_leaves_its_work_untouched(self):
        self.make_demo()
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=0) as progress:
            self.env['liwan.payments.service']._liwan_cron_resolve_card_charges()
            progress.assert_not_called()

    def test_demo_provider_api_refuses_before_sync_even_with_the_feature_open(self):
        self.login_admin()
        self.make_demo()
        with patch.object(type(self.paymob), '_liwan_payments_sync', return_value='synced') as sync:
            for method, suffix, payload in (
                ('POST', '/sync', None),
                ('PATCH', '', {'state': 'enabled'}),
            ):
                response = self.api(method, f'/api/v1/payments/providers/{self.paymob.id}{suffix}', json=payload)
                self.assertEqual((response.status_code, response.json().get('code')), (403, 'demo_external_disabled'))
            sync.assert_not_called()

    def test_a_valid_incoming_payment_is_still_recorded_once_when_outward_is_disabled(self):
        tx = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)])
        notification = self.paymob_notification(tx, 11500)
        self.make_demo()
        with patch(TRANSPORT) as transport:
            for _attempt in range(2):
                tx._process('paymob', notification)
                tx._liwan_post_process_now()
            transport.assert_not_called()
        self.assertEqual(tx.state, 'done')
        self.assertTrue(tx.is_post_processed)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)
