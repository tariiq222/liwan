# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LiwanPayerCase
from .test_payment_providers import FakeResponse, paymob_gateway
from .test_saved_cards import (
    CommittedChargeCase,
    FakeGateway,
    SavedCardCase,
    payment_of,
)
from odoo.addons.liwan_api.tests.common import _linked_features, set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.models.card_setup_service import CardSetupRefused
from odoo.addons.liwan_payments.models.payer_service import RECONCILE_AFTER
from odoo.addons.liwan_payments.models.payment_provider import (
    _MOYASAR_CHARGE_CONTEXT,
    _MOYASAR_CHARGE_TOKEN,
)
from odoo.addons.liwan_payments.models.payments_charge_service import CRON_RESOLVE_AFTER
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


@tagged('post_install', '-at_install', 'liwan')
class TestCardChargeOutcomeGuard(SavedCardCase):
    """A closed charge gate still records existing money through an exact, read-only inquiry."""

    def waiting_attempt(self):
        self.save_card()
        attempt = self.open_attempt()
        self.age(attempt, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.unstamp(attempt)
        return attempt

    def set_tenant(self, **values):
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)

    def assert_settled_once(self, attempt):
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.is_post_processed, self.invoice.payment_state), ('done', True, 'paid'))
        self.assertEqual(len(self.gateway.posts()), 1)
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]), 1)

    def test_a_closed_charge_gate_records_an_existing_outcome_with_the_payments_feature_closed(self):
        attempt = self.waiting_attempt()
        self.holds_payment_as('paid')
        set_probe_feature(self, key='payments.enabled', enabled=False)
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', return_value=False):
            for _run in range(2):
                self.service._liwan_cron_resolve_card_charges()
        self.assert_settled_once(attempt)

    def test_non_payment_suspension_still_records_the_existing_charge(self):
        attempt = self.waiting_attempt()
        self.holds_payment_as('paid')
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        for _run in range(2):
            self.service._liwan_cron_resolve_card_charges()
        self.assert_settled_once(attempt)

    def test_expiry_still_records_the_existing_charge(self):
        attempt = self.waiting_attempt()
        self.holds_payment_as('paid')
        self.set_tenant(valid_until=fields.Date.today() - timedelta(days=1))
        self.service._liwan_cron_resolve_card_charges()
        self.assert_settled_once(attempt)

    def test_demo_refuses_even_a_direct_outcome_resolution_without_stamping_the_attempt(self):
        attempt = self.waiting_attempt()
        self.set_commercial_mode('saas')
        self.set_tenant(is_demo=True, demo_expires_at=fields.Datetime.now() + timedelta(hours=24))
        self.gateway.sent.clear()
        self.service._liwan_charge_resolve(attempt.id)
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()
        self.assertEqual(self.gateway.sent, [])
        self.assertEqual((attempt.state, attempt.liwan_gateway_checked_at), ('draft', False))

    def test_vendor_hold_and_unknown_lifecycle_leave_the_existing_attempt_untouched(self):
        attempt = self.waiting_attempt()
        self.set_tenant(status='suspended', suspension_reason='vendor')
        self.gateway.sent.clear()
        for state in ('suspended', 'restore_frozen'):
            with self.subTest(state=state), patch.object(
                type(self.env['liwan.entitlement.service']), '_liwan_effective_state', return_value=state,
            ):
                self.service._liwan_charge_resolve(attempt.id)
                self.service._liwan_cron_resolve_card_charges()
                self.env.invalidate_all()
                self.assertEqual(self.gateway.sent, [])
                self.assertEqual((attempt.state, attempt.liwan_gateway_checked_at), ('draft', False))

    def test_a_missing_payment_under_a_closed_gate_is_neither_resent_nor_ended(self):
        attempt = self.waiting_attempt()
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        result = self.service._liwan_charge_resolve(attempt.id)
        self.env.invalidate_all()
        self.assertEqual((result['state'], result['reason']), ('unknown', 'unreachable'))
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.assertEqual((len(self.gateway.posts()), self.gateway.count('GET', '/payments/')), (1, 1))

    def test_an_authentication_demand_under_a_closed_gate_is_not_voided_and_can_later_settle(self):
        attempt = self.waiting_attempt()
        self.gateway.on('GET', '/payments/', lambda _path, _body: (
            200, payment_of(attempt, 'initiated', source={'transaction_url': 'https://3ds.example.test/held'}),
        ))
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        result = self.service._liwan_charge_resolve(attempt.id)
        self.env.invalidate_all()
        self.assertEqual(result['state'], 'in_progress')
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', 'authentication_required'))
        self.assertEqual(self.gateway.count('POST', '/payments/'), 0)
        self.unstamp(attempt)
        self.holds_payment_as('paid')
        self.service._liwan_cron_resolve_card_charges()
        self.assert_settled_once(attempt)

    def test_only_a_registered_offline_attempt_can_receive_an_outcome_inquiry(self):
        attempt = self.waiting_attempt()
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        self.gateway.sent.clear()
        for values in ({'operation': 'online_redirect'}, {'liwan_given_id': False}):
            with self.subTest(values=values), self.env.cr.savepoint():
                attempt.write(values)
                self.env.flush_all()
                self.service._liwan_charge_resolve(attempt.id)
                self.env.invalidate_all()
                self.assertFalse(attempt.liwan_gateway_checked_at)
                self.assertEqual(self.gateway.sent, [])
                # A savepoint is not rolled back on success; restore the real attempt for the next case.
                attempt.write({'operation': 'offline', 'liwan_given_id': self.gateway.last_post['given_id']})
        self.service._liwan_charge_resolve(987654321)
        self.assertEqual(self.gateway.sent, [])

    def test_an_outcome_scope_cannot_send_another_request_or_survive_a_full_hold(self):
        attempt = self.waiting_attempt()
        self.holds_payment_as('initiated')
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        captured = []
        original = type(self.moyasar)._send_api_request

        def capture(provider, method, endpoint, **kwargs):
            captured.append(provider)
            return original(provider, method, endpoint, **kwargs)

        with patch.object(type(self.moyasar), '_send_api_request', capture):
            self.service._liwan_charge_resolve(attempt.id)
        self.assertEqual(len(captured), 1)
        scoped = captured[0]
        endpoint = f'/payments/{attempt.liwan_given_id}'
        self.gateway.sent.clear()
        for provider, method, path in (
            (scoped, 'GET', '/payments/another-payment'),
            (scoped, 'POST', endpoint),
            (scoped, 'POST', '/payments'),
            (scoped.browse(self.paymob.id), 'GET', endpoint),
            (self.moyasar, 'GET', endpoint),
        ):
            with self.subTest(provider=provider.id, method=method, path=path), self.assertRaises(UserError):
                provider._send_api_request(method, path)
        self.set_tenant(suspension_reason='vendor')
        with self.assertRaises(UserError):
            scoped._send_api_request('GET', endpoint)
        self.set_tenant(status='active', suspension_reason=False)
        self.set_commercial_mode('saas')
        self.set_tenant(is_demo=True, demo_expires_at=fields.Datetime.now() + timedelta(hours=24))
        with self.assertRaises(UserError):
            scoped._send_api_request('GET', endpoint)
        self.assertEqual(self.gateway.sent, [])

    def test_a_prepared_charge_cannot_be_sent_after_the_gate_closes(self):
        attempt = self.waiting_attempt()
        plan = self.service._liwan_charge_request(attempt)
        self.assertTrue(plan)
        self.set_tenant(status='suspended', suspension_reason='non_payment')
        self.gateway.sent.clear()
        result = self.service._liwan_charge_send(plan)
        self.assertEqual(result, {'state': 'unknown', 'reason': 'unreachable', 'transaction_id': attempt.id})
        with self.assertRaises(UserError):
            self.moyasar._send_api_request('POST', '/payments', json=plan['payload'])
        self.assertEqual(self.gateway.sent, [])
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.assertFalse(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]))

    def test_feature_only_closure_holds_a_missing_payment_without_resending(self):
        attempt = self.waiting_attempt()
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_may_act_outward())
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        result = self.service._liwan_charge_resolve(attempt.id)
        self.env.invalidate_all()
        self.assertEqual((result['state'], attempt.state, attempt.liwan_charge_reason), ('unknown', 'draft', False))
        self.assertEqual((len(self.gateway.posts()), self.gateway.count('GET', '/payments/')), (1, 1))

    def test_feature_only_closure_does_not_void_an_authentication_demand(self):
        attempt = self.waiting_attempt()
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_may_act_outward())
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.gateway.on('GET', '/payments/', lambda _path, _body: (
            200, payment_of(attempt, 'initiated', source={'transaction_url': 'https://3ds.example.test/held'}),
        ))
        self.service._liwan_charge_resolve(attempt.id)
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', 'authentication_required'))
        self.assertEqual((self.gateway.count('GET', '/payments/'), self.gateway.count('POST', '/payments/')), (1, 0))

    def test_feature_only_closure_refuses_a_prepared_send(self):
        attempt = self.waiting_attempt()
        plan = self.service._liwan_charge_request(attempt)
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_may_act_outward())
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.gateway.sent.clear()
        result = self.service._liwan_charge_send(plan)
        self.assertEqual(result, {'state': 'unknown', 'reason': 'unreachable', 'transaction_id': attempt.id})
        with self.assertRaises(UserError):
            self.moyasar._send_api_request('POST', '/payments', json=plan['payload'])
        self.assertEqual(self.gateway.sent, [])
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.liwan_charge_reason), ('draft', False))
        self.assertFalse(self.env['account.payment'].search_count([('payment_transaction_id', '=', attempt.id)]))


@tagged('post_install', '-at_install', 'liwan')
class TestCommittedPaymentPolicy(CommittedChargeCase):
    """A later committed hold beats a warm active caller at the transport boundary."""

    def assert_committed_hold(self, reason, fail_after_hold=False):
        world = self.committed_world()
        gateway = FakeGateway()
        try:
            with self.registry.cursor() as setup:
                env = api.Environment(setup, SUPERUSER_ID, world.context)
                profile = env.ref('liwan_platform.tenant_profile')
                profile.with_context(**{OPERATOR_CONTEXT: True}).write({
                    'status': 'active', 'suspension_reason': False, 'is_demo': False,
                    'features': {**profile.features, 'payments.enabled': True},
                })
                setup.commit()
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                provider = env['payment.provider'].browse(world.provider_id)
                entitlement = env['liwan.entitlement.service']
                # A real stored offline attempt whose exact server-issued scope is retained by the warm caller.
                tx = env['payment.transaction'].create({
                    'provider_id': provider.id, 'payment_method_id': env.ref('payment.payment_method_card').id,
                    'token_id': world.card_id, 'reference': world.label, 'amount': 115,
                    'currency_id': env.ref('base.SAR').id, 'partner_id': world.partner_id,
                    'operation': 'offline', 'liwan_given_id': world.label,
                    'invoice_ids': [Command.set([world.move_id])],
                })
                cursor.commit()  # The send's independent settlement cursor must be able to lock this attempt.
                # Warm the caller after committing: its active policy must predate the independent hold below.
                self.assertTrue(entitlement._liwan_may_act_outward())
                self.assertTrue(entitlement._liwan_external_comms_allowed())
                self.assertTrue(entitlement._liwan_feature_included('payments.enabled'))
                endpoint = f'/payments/{tx.liwan_given_id}'
                scoped = provider.with_context(**{
                    _MOYASAR_CHARGE_CONTEXT: (_MOYASAR_CHARGE_TOKEN, provider.id, endpoint),
                })
                service = env['liwan.payments.service']
                plan = service._liwan_charge_request(tx)
                self.assertTrue(plan)
                with self.registry.cursor() as change:
                    changing = api.Environment(change, SUPERUSER_ID, world.context).ref('liwan_platform.tenant_profile')
                    changing.with_context(**{OPERATOR_CONTEXT: True}).write({
                        'status': 'suspended', 'suspension_reason': reason,
                    })
                    change.commit()
                if fail_after_hold:
                    self.fail('synthetic assertion after committed hold')
                self.assertTrue(entitlement._liwan_may_act_outward(), 'the caller still holds its warm active policy')
                with patch(TRANSPORT, side_effect=gateway):
                    result = service._liwan_charge_send(plan)
                    self.assertEqual(result, {'state': 'unknown', 'reason': 'unreachable', 'transaction_id': tx.id})
                    for method, path in (('POST', '/payments'), ('POST', f'{endpoint}/void')):
                        with self.subTest(method=method, path=path), self.assertRaises(UserError):
                            provider._send_api_request(method, path)
                    if reason == 'vendor':
                        with self.assertRaises(UserError):
                            scoped._send_api_request('GET', endpoint)
                self.assertEqual(gateway.sent, [])
                env.invalidate_all()
                self.assertEqual((tx.state, tx.liwan_charge_reason), ('draft', False))
                self.assertFalse(env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]))
                cursor.rollback()
        finally:
            try:
                self.restore_payment_policy(world.context, world.policy_restore)
            finally:
                self.discard(world)

    def test_a_committed_vendor_hold_refuses_a_warm_scoped_inquiry_and_payment_posts(self):
        self.assert_committed_hold('vendor')

    def test_a_committed_nonpayment_hold_refuses_posts_from_a_warm_active_caller(self):
        self.assert_committed_hold('non_payment')

    def assert_policy_cleanup(self, initially_enabled, fail_after_hold):
        context = {'allowed_company_ids': [self.env.ref('base.main_company').id]}
        original = self.snapshot_payment_policy(context)
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, context)
                profile = env.ref('liwan_platform.tenant_profile')
                if initially_enabled is None:
                    profile.with_context(**{OPERATOR_CONTEXT: True}).write({
                        'features': None, 'retained_read_features': None, 'terminology': None,
                        'policy_revision': 0, 'quota_revision': 0,
                    })
                else:
                    profile._liwan_initialize_legacy_policy(env['liwan.feature.registry']._liwan_installed_module_ids())
                    profile.with_context(**{OPERATOR_CONTEXT: True}).write({
                        'features': {
                            **profile.features,
                            **dict.fromkeys(_linked_features(env, 'payments.enabled', initially_enabled), initially_enabled),
                        },
                        'retained_read_features': [],
                    })
                cursor.commit()
            with self.registry.cursor() as cursor:
                expected = self.payment_policy_values(api.Environment(cursor, SUPERUSER_ID, context))
            if fail_after_hold:
                with self.assertRaisesRegex(AssertionError, 'synthetic assertion after committed hold'):
                    self.assert_committed_hold('vendor', fail_after_hold=True)
            else:
                self.assert_committed_hold('vendor')
            with self.registry.cursor() as cursor:
                self.assertEqual(self.payment_policy_values(api.Environment(cursor, SUPERUSER_ID, context)), expected)
            # A repeated restoration must be a no-op, including its policy revision and retained fields.
            pending = self.snapshot_payment_policy(context)
            self.restore_payment_policy(context, pending)
            self.restore_payment_policy(context, pending)
            with self.registry.cursor() as cursor:
                self.assertEqual(self.payment_policy_values(api.Environment(cursor, SUPERUSER_ID, context)), expected)
        finally:
            self.restore_payment_policy(context, original)

    def test_committed_policy_cleanup_is_exact_from_either_initial_feature_state(self):
        for initially_enabled in (None, True, False):
            with self.subTest(initially_enabled=initially_enabled):
                self.assert_policy_cleanup(initially_enabled, fail_after_hold=False)

    def test_committed_policy_cleanup_is_exact_after_an_assertion_failure(self):
        for initially_enabled in (None, True, False):
            with self.subTest(initially_enabled=initially_enabled):
                self.assert_policy_cleanup(initially_enabled, fail_after_hold=True)
