# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from unittest.mock import patch

import requests

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import PAYMOB_CREDENTIALS, LiwanPaymentsCase, company_values
from .test_saved_cards import CommittedChargeCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.controllers.providers import PaymentProviderController

PROVIDER_KEYS = {
    'id', 'code', 'name', 'state', 'credentials', 'configured', 'methods', 'account_country', 'account_country_options',
}
LIST = '/api/v1/payments/providers'
CONTROLLER_LOGGER = 'odoo.addons.liwan_payments.controllers.providers'
PROVIDER_LOGGER = 'odoo.addons.payment.models.payment_provider'
PAYMOB_TOKEN = 'paymob_bearer_token_never_logged'
# A refusal built from synthetic values only: no real gateway, key or target is involved. Each
# category is distinct so a failure log that repeats one of them is named without printing it.
REJECTION_STATUS = 401
REJECTION_REASON = 'synthetic_gateway_reason'
REJECTION_URL = 'https://gateway.invalid/synthetic_gateway_path'
REJECTION_BODY = 'synthetic_gateway_body'
EXTERNAL_GATEWAY_TEXT = {'body': REJECTION_BODY, 'reason': REJECTION_REASON, 'url': REJECTION_URL}


class FakeResponse:
    """The parts of ``requests.Response`` the stock payment request helpers read."""

    ok = True
    status_code = 200
    reason = 'OK'

    def __init__(self, url, body):
        self.url = url
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


def paymob_gateway(method, url, **kwargs):
    """A Paymob account with one online card gateway."""
    if url.endswith('/api/auth/tokens'):
        return FakeResponse(url, {'token': PAYMOB_TOKEN})
    if method == 'GET':
        return FakeResponse(url, {'results': [{
            'id': 11, 'gateway_type': 'VPC', 'integration_type': 'online', 'is_auth': False,
            'created_at': '2026-10-28T10:00:00', 'integration_name': 'card',
        }]})
    return FakeResponse(url, {})


class RejectedResponse(FakeResponse):
    """A gateway answer that refuses the check, carrying text no failure log may repeat."""

    ok = False
    status_code = REJECTION_STATUS
    reason = REJECTION_REASON

    def __init__(self):
        super().__init__(REJECTION_URL, {'detail': REJECTION_BODY})

    def raise_for_status(self):
        raise requests.exceptions.HTTPError(f'{self.status_code} {self.reason}')


def rejecting_gateway(method, url, **kwargs):
    """The stock Paymob calls with the token handshake accepted and the integration list refused."""
    if url.endswith('/api/auth/tokens'):
        return FakeResponse(url, {'token': PAYMOB_TOKEN})
    return RejectedResponse()


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentProviders(LiwanPaymentsCase):

    def provider_url(self, provider=None, suffix=''):
        return f'{LIST}/{(provider or self.paymob).id}{suffix}'

    def patch_provider(self, payload, provider=None):
        return self.api('PATCH', self.provider_url(provider), json=payload)

    def stub_sync(self, result='success', error=None):
        """Replace the stock Paymob sync (network calls) for one test."""
        def sync(provider):
            if error:
                raise error
            return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {'type': result}}
        self.patch(type(self.env['payment.provider']), 'action_sync_paymob_payment_methods', sync)

    def fresh(self):
        """The Paymob provider as the HTTP requests left it (the test cache does not see their writes)."""
        self.env.invalidate_all()
        return self.paymob

    def assert_no_secret_in(self, text):
        for value in (*PAYMOB_CREDENTIALS.values(), PAYMOB_TOKEN):
            self.assertNotIn(value, text)

    def test_the_list_shows_the_current_company_paymob_with_the_whitelisted_shape(self):
        self.login_admin()
        response = self.api('GET', LIST)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['total'], len(body['items']))
        item = next(row for row in body['items'] if row['code'] == 'paymob')
        self.assertEqual(set(item), PROVIDER_KEYS)
        self.assertEqual((item['id'], item['state'], item['configured']), (self.paymob.id, 'disabled', False))
        self.assertEqual([entry['field'] for entry in item['credentials']], list(PAYMOB_CREDENTIALS))
        # Saudi Arabia opens the list and is the country shown until the tenant chooses another.
        self.assertEqual(item['account_country_options'], ['SA', 'AE', 'EG', 'OM'])
        self.assertEqual(item['account_country'], 'SA')

    def test_other_companies_and_providers_liwan_does_not_offer_are_the_same_404(self):
        other = self.env['res.company'].create(company_values('Payments company B'))
        foreign = self.paymob.copy({'company_id': other.id})
        unoffered = self.env['payment.provider'].create({'name': 'Not offered', 'code': 'none'})
        self.login_admin()
        ids = {row['id'] for row in self.api('GET', LIST).json()['items']}
        self.assertFalse(ids & {foreign.id, unoffered.id})
        for provider in (foreign, unoffered):
            for method, suffix, payload in (('PATCH', '', {'state': 'disabled'}), ('POST', '/sync', None)):
                with self.subTest(provider=provider.name, method=method):
                    response = self.api(method, self.provider_url(provider, suffix), json=payload)
                    self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))

    def test_credentials_are_write_only(self):
        self.login_admin()
        response = self.patch_provider({'credentials': PAYMOB_CREDENTIALS})
        self.assertEqual(response.status_code, 200)
        self.assert_no_secret_in(response.text)
        self.assertTrue(response.json()['configured'])
        self.assertTrue(all(entry['present'] for entry in response.json()['credentials']))
        self.assertEqual(self.fresh().sudo().paymob_secret_key, PAYMOB_CREDENTIALS['paymob_secret_key'])
        self.assert_no_secret_in(self.api('GET', LIST).text)

    def test_an_employee_cannot_read_the_secret_key(self):
        self.paymob.sudo().write({'paymob_secret_key': PAYMOB_CREDENTIALS['paymob_secret_key']})
        with self.assertRaises(AccessError):
            self.paymob.with_user(self.employee).read(['paymob_secret_key'])

    def test_the_payments_manager_cannot_read_any_gateway_secret(self):
        """Issue #512: the role that manages gateways must not read the keys that authenticate them."""
        self.paymob.sudo().write(PAYMOB_CREDENTIALS)
        manager = self.env.ref('liwan_payments.group_cap_payments_providers_manage')
        role = self.env['liwan.access.role'].create({
            'key': 'providers_only', 'name_ar': 'بوابات', 'name_en': 'gateways', 'type': 'custom',
            'permission_ids': [Command.set(
                self.env['liwan.access.permission'].search([('key', '=', 'payments.providers.manage')]).ids,
            )],
        })
        user = new_test_user(
            self.env, login='providers_only', password='providers_only_pass_123',
            name='Gateways only', groups='liwan_core.group_employee',
        )
        user.group_ids = [Command.link(manager.id)]
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': role.id, 'company_id': self.env.company.id},
        ])
        self.assertTrue(user.has_group('liwan_payments.group_cap_payments_providers_manage'))
        provider = self.paymob.with_user(user)
        for field in ('paymob_secret_key', 'paymob_hmac_key', 'paymob_api_key'):
            with self.subTest(field=field), self.assertRaises(AccessError):
                provider.read([field])
            # Export goes through the ORM's own field read as well: a caller without export
            # rights is refused with UserError, and one who has them hits the field's AccessError.
            # Odoo's assertRaises cannot take a tuple containing AccessError, so the type is checked.
            with self.subTest(field=field, export='export'):
                try:
                    provider.export_data([field])
                except (AccessError, UserError):
                    pass
                else:
                    self.fail(f'{field} was exported to a payments manager')

    def test_the_presence_check_reports_booleans_without_reading_values(self):
        """The only thing the API learns about a secret is whether it is set."""
        self.paymob.sudo().write(PAYMOB_CREDENTIALS)
        self.login_admin()
        payload = self.api('GET', LIST).json()
        credentials = payload['items'][0]['credentials']
        self.assertTrue(all(isinstance(entry['present'], bool) for entry in credentials))
        self.assert_no_secret_in(self.api('GET', LIST).text)

    def test_setting_credentials_needs_the_capability_and_the_current_company(self):
        values = {'paymob_hmac_key': 'new_hmac_never_read'}
        before = self.fresh().sudo().paymob_hmac_key
        with self.assertRaises(AccessError):
            self.paymob.with_user(self.employee)._liwan_payments_set_credentials(values)
        other = self.env['res.company'].create(company_values('Payments company D'))
        foreign = self.paymob.copy({'company_id': other.id})
        with self.assertRaises(AccessError):
            foreign.with_user(self.admin)._liwan_payments_set_credentials(values)
        self.assertEqual(self.fresh().sudo().paymob_hmac_key, before, 'a refused call writes nothing')
        self.paymob.with_user(self.admin)._liwan_payments_set_credentials(values)
        self.assertEqual(self.fresh().sudo().paymob_hmac_key, 'new_hmac_never_read')

    def test_switching_on_needs_every_credential_then_checks_the_gateway(self):
        self.stub_sync()
        self.login_admin()
        self.patch_provider({'credentials': {'paymob_public_key': PAYMOB_CREDENTIALS['paymob_public_key']}})
        refused = self.patch_provider({'state': 'test'})
        self.assertEqual(
            (refused.status_code, refused.json()['code'], refused.json()['field']),
            (422, 'provider_not_configured', 'credentials.paymob_secret_key'),
        )
        self.assertEqual(self.fresh().state, 'disabled')
        accepted = self.patch_provider({'credentials': PAYMOB_CREDENTIALS, 'state': 'test'})
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual((accepted.json()['state'], accepted.json()['account_country']), ('test', 'SA'))
        provider = self.fresh()
        self.assertEqual(provider.available_currency_ids.mapped('name'), ['SAR'])
        self.assertFalse(provider.is_published)
        self.assertIn('card', accepted.json()['methods'])
        live = self.patch_provider({'state': 'enabled'})
        self.assertEqual((live.json()['state'], self.fresh().is_published), ('enabled', True))
        off = self.patch_provider({'state': 'disabled'})
        self.assertEqual((off.json()['state'], self.fresh().is_published), ('disabled', False))

    def test_a_failed_gateway_check_keeps_nothing_of_the_update(self):
        self.login_admin()
        self.patch_provider({'credentials': PAYMOB_CREDENTIALS})
        for stub, code in (
            ({'error': ValidationError('Paymob: invalid key egy_sk_test_never_returned')}, 'provider_sync_failed'),
            ({'error': KeyError('token')}, 'provider_sync_failed'),
            ({'result': 'warning'}, 'methods_missing'),
        ):
            with self.subTest(code=code, stub=stub), mute_logger(CONTROLLER_LOGGER):
                self.stub_sync(**stub)
                response = self.patch_provider({'state': 'test', 'account_country': 'AE'})
                self.assertEqual((response.status_code, response.json()['code']), (422, code))
                self.assert_no_secret_in(response.text)
                provider = self.fresh()
                self.assertEqual((provider.state, provider.paymob_account_country_id.code), ('disabled', False))

    def test_the_account_country_is_a_tenant_choice_with_saudi_arabia_by_default(self):
        self.stub_sync()
        self.login_admin()
        response = self.patch_provider({'credentials': PAYMOB_CREDENTIALS, 'account_country': 'AE', 'state': 'test'})
        self.assertEqual((response.status_code, response.json()['account_country']), (200, 'AE'))
        self.assertEqual(self.fresh().available_currency_ids.mapped('name'), ['AED'])
        refused = self.patch_provider({'account_country': 'US'})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'account_country'))

    def test_the_update_refuses_unknown_and_invalid_input(self):
        self.login_admin()
        cases = (
            ({}, 'invalid', None),
            ({'name': 'Renamed'}, 'unknown_field', 'name'),
            ({'state': 'paused'}, 'invalid', 'state'),
            ({'credentials': {}}, 'invalid', 'credentials'),
            ({'credentials': {'paymob_password': 'x'}}, 'unknown_field', 'credentials.paymob_password'),
            ({'credentials': {'paymob_api_key': '   '}}, 'invalid', 'credentials.paymob_api_key'),
            ({'credentials': {'paymob_api_key': ' ' + 'k' * 513 + ' '}}, 'invalid', 'credentials.paymob_api_key'),
        )
        for payload, code, field in cases:
            with self.subTest(payload=payload):
                response = self.patch_provider(payload)
                self.assertEqual((response.status_code, response.json()['code']), (422, code))
                self.assertEqual(response.json().get('field'), field)
        self.assertFalse(self.fresh()._liwan_payments_configured())

    def test_a_padded_credential_of_the_maximum_length_is_trimmed_and_accepted(self):
        self.login_admin()
        response = self.patch_provider({'credentials': {'paymob_api_key': ' ' + 'k' * 512 + ' '}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.fresh().paymob_api_key, 'k' * 512)

    def test_sync_needs_a_switched_on_and_configured_gateway(self):
        self.login_admin()
        off = self.api('POST', self.provider_url(suffix='/sync'))
        self.assertEqual((off.status_code, off.json()['code']), (422, 'provider_disabled'))
        self.stub_sync()
        self.patch_provider({'credentials': PAYMOB_CREDENTIALS, 'state': 'test'})
        for result, status in (('success', 'synced'), ('warning', 'methods_missing')):
            with self.subTest(status=status):
                self.stub_sync(result=result)
                response = self.api('POST', self.provider_url(suffix='/sync'))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(set(response.json()), {'provider', 'status'})
                self.assertEqual(response.json()['status'], status)
                self.assertEqual(set(response.json()['provider']), PROVIDER_KEYS)
                self.assert_no_secret_in(response.text)

    def test_a_gateway_failure_answers_a_stable_code_and_logs_no_gateway_text(self):
        self.stub_sync()
        self.login_admin()
        self.patch_provider({'credentials': PAYMOB_CREDENTIALS, 'state': 'test'})
        self.stub_sync(error=ValidationError('Paymob: invalid key egy_sk_test_never_returned'))
        with self.assertLogs(CONTROLLER_LOGGER, level='WARNING') as logs:
            response = self.api('POST', self.provider_url(suffix='/sync'))
        self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
        self.assert_no_secret_in(response.text)
        self.assert_no_secret_in('\n'.join(logs.output))

    def test_the_real_stock_sync_runs_as_the_manager_and_logs_no_key_or_token(self):
        provider = self.paymob.with_user(self.admin)
        # The keys are system-only (issue #512): the manager writes them through the one elevated
        # path the controller uses, exactly as the API does.
        provider._liwan_payments_set_credentials(PAYMOB_CREDENTIALS)
        provider._liwan_payments_ensure_account_country()
        provider._liwan_payments_set_state('test')
        target = 'odoo.addons.payment.models.payment_provider.requests.request'
        with patch(target, side_effect=paymob_gateway) as request, self.assertLogs(PROVIDER_LOGGER, level='INFO') as logs:
            self.assertEqual(provider._liwan_payments_sync(), 'synced')
        self.assert_no_secret_in('\n'.join(logs.output))
        renamed = [call.kwargs.get('json') for call in request.call_args_list if call.args[0] == 'PUT']
        self.assertEqual(renamed, [{'integration_name': 'cardtest'}])

    def test_a_rejected_gateway_check_logs_provider_and_status_but_no_gateway_text(self):
        """The stock path logs the refusal: keep the provider id and numeric status, drop the gateway's text."""
        provider = self.paymob.with_user(self.admin)
        provider._liwan_payments_set_credentials(PAYMOB_CREDENTIALS)
        provider._liwan_payments_ensure_account_country()
        provider._liwan_payments_set_state('test')
        self.login_admin()
        target = 'odoo.addons.payment.models.payment_provider.requests.request'
        with patch(target, side_effect=rejecting_gateway), self.assertLogs(level='INFO') as logs:
            response = self.api('POST', self.provider_url(suffix='/sync'))
        self.assertEqual((response.status_code, response.json()['code']), (422, 'provider_sync_failed'))
        rendered = [record.getMessage() for record in logs.records]
        self.assert_no_secret_in(response.text)
        self.assert_no_secret_in('\n'.join(rendered))
        self.assertEqual(
            {category for category, text in EXTERNAL_GATEWAY_TEXT.items() if text in response.text},
            set(), 'the browser answer repeats the gateway text',
        )
        self.assertEqual(
            {category for category, text in EXTERNAL_GATEWAY_TEXT.items() if any(text in line for line in rendered)},
            set(), 'a failure log repeats the gateway text',
        )
        self.assertTrue(
            any(str(provider.id) in line and str(REJECTION_STATUS) in line for line in rendered),
            'the failure log states the provider id and the numeric HTTP status',
        )

    def test_switching_on_runs_the_stock_side_effects(self):
        cron = self.env.ref('payment.cron_post_process_payment_tx')
        self.assertFalse(cron.active)
        card = self.env.ref('payment.payment_method_card')
        self.stub_sync()
        self.login_admin()
        self.patch_provider({'credentials': PAYMOB_CREDENTIALS, 'state': 'test'})
        self.env.invalidate_all()
        self.assertTrue(cron.active, 'switching a gateway on activates the payment post-processing cron')
        self.assertTrue(card.active, 'switching a gateway on activates its default payment methods')
        token = self.env['payment.token'].create({
            'provider_id': self.paymob.id, 'payment_method_id': card.id,
            'partner_id': self.employee.partner_id.id, 'provider_ref': 'liwan-test', 'payment_details': '4242',
            'liwan_consent_at': fields.Datetime.now(),
        })
        self.patch_provider({'state': 'enabled'})
        self.env.invalidate_all()
        self.assertFalse(token.active, 'a test/live switch archives the saved tokens of the provider')

    def test_switching_the_last_gateway_off_keeps_the_cron_while_a_payment_waits(self):
        cron = self.env.ref('payment.cron_post_process_payment_tx')
        self.paymob.sudo().write({
            **PAYMOB_CREDENTIALS, 'paymob_account_country_id': self.env.ref('base.sa').id, 'state': 'test',
        })
        Transaction = self.env['payment.transaction']
        Transaction.create({
            'provider_id': self.paymob.id, 'payment_method_id': self.env.ref('payment.payment_method_card').id,
            'reference': 'LIWAN-WAITING', 'amount': 10.0, 'currency_id': self.env.company.currency_id.id,
            'partner_id': self.employee.partner_id.id, 'state': 'done', 'is_post_processed': False,
        })
        self.paymob.sudo().write({'state': 'disabled'})
        self.assertTrue(cron.active)

    def test_the_state_switch_checks_the_capability_and_the_company_itself(self):
        with self.assertRaises(AccessError):
            self.paymob.with_user(self.employee)._liwan_payments_set_state('test')
        other = self.env['res.company'].create(company_values('Payments company C'))
        foreign = self.paymob.copy({'company_id': other.id})
        with self.assertRaises(AccessError):
            foreign.with_user(self.admin)._liwan_payments_set_state('disabled')

    def test_the_capability_gate_is_declared_and_refuses_an_employee(self):
        for handler in (
            PaymentProviderController.list_providers,
            PaymentProviderController.update_provider,
            PaymentProviderController.sync_provider,
        ):
            self.assertEqual(handler._liwan_capability_keys, ('payments.providers.manage',), handler.__name__)
        self.authenticate('api_emp', 'api_emp_pass_123')
        for method, url in (('GET', LIST), ('PATCH', self.provider_url()), ('POST', self.provider_url(suffix='/sync'))):
            with self.subTest(method=method):
                response = self.api(method, url, json={'state': 'test'} if method == 'PATCH' else None)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.fresh().state, 'disabled')

    def test_a_closed_feature_refuses_every_route(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.login_admin()
        self.assertEqual(self.api('GET', LIST).status_code, 403)
        self.assertEqual(self.patch_provider({'state': 'disabled'}).status_code, 403)
        self.assertEqual(self.api('POST', self.provider_url(suffix='/sync')).status_code, 403)


@tagged('post_install', '-at_install', 'liwan')
class TestCommittedPaymentFixtureCleanup(CommittedChargeCase):
    """A committed concurrency fixture must leave the next payment test's runtime unchanged."""

    def test_discard_restores_shared_payment_runtime(self):
        context = {'allowed_company_ids': [self.env.ref('base.main_company').id]}
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, context)
            cron = env.ref('payment.cron_post_process_payment_tx')
            sar = env.ref('base.SAR')
            methods = env['payment.method'].with_context(active_test=False).search([])
            original = (cron.active, sar.active, {method.id: method.active for method in methods})

        def restore_original():
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, context)
                for method_id, active in original[2].items():
                    method = env['payment.method'].browse(method_id)
                    if method.active != active:
                        method.active = active
                env.ref('base.SAR').active = original[1]
                env.ref('payment.cron_post_process_payment_tx').active = original[0]
                cursor.commit()

        self.addCleanup(restore_original)
        for initially_active in (False, True):
            with self.subTest(initially_active=initially_active):
                active_world = self.committed_world() if initially_active else None
                try:
                    with self.registry.cursor() as cursor:
                        env = api.Environment(cursor, SUPERUSER_ID, context)
                        env.ref('payment.cron_post_process_payment_tx').active = initially_active
                        methods = env['payment.method'].with_context(active_test=False).search([])
                        method_ids = methods.ids
                        method_states = methods.mapped('active')
                        method_line_fields = ['name', 'payment_provider_id', 'journal_id', 'payment_method_id', 'payment_account_id']
                        method_lines = env['account.payment.method.line'].search([]).read(method_line_fields)
                        cursor.commit()
                    world = self.committed_world()
                    self.discard(world)
                    with self.registry.cursor() as cursor:
                        env = api.Environment(cursor, SUPERUSER_ID, context)
                        with self.subTest(surface='cron'):
                            self.assertEqual(env.ref('payment.cron_post_process_payment_tx').active, initially_active)
                        with self.subTest(surface='currency'):
                            self.assertEqual(env.ref('base.SAR').active, original[1])
                        with self.subTest(surface='methods'):
                            self.assertEqual(env['payment.method'].browse(method_ids).mapped('active'), method_states)
                        with self.subTest(surface='method_lines'):
                            self.assertEqual(env['account.payment.method.line'].search([]).read(method_line_fields), method_lines)
                finally:
                    if active_world:
                        self.discard(active_world)
