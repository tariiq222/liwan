# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The human check a route of a publishable key runs (``controllers/human_check.py``), through a route of this file."""
import os
from unittest.mock import patch

from odoo import http
from odoo.exceptions import ConcurrencyError, UserError
from odoo.http import request
from odoo.tests import tagged

from .test_integration_keys_auth import BOUND_MODEL, ORIGIN, IntegrationKeyCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_integrations_sa.controllers.human_check import verify_human
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

HUMAN = '/api/v1/integration/test/human'
HUMAN_REPLAYED = '/api/v1/integration/test/human-replayed'
HUMAN_ATTEMPTS = []
LOGGER = 'odoo.addons.liwan_integrations_sa.controllers.human_check'
SITE_KEY = '0x4AAAAAAA-site-key-0123'
SECRET_KEY = 'turnstile-secret-key-0123456789'
VERIFY = 'odoo.addons.liwan_integrations_sa.providers.turnstile.verify'


def verdict(hostname='forms.example.com', *, success=True):
    return {'success': success, 'hostname': hostname, 'error_codes': ()}


def check_human(record_id, token):
    key = integration_key()
    key._liwan_require_bound(BOUND_MODEL, record_id)
    connection = request.env['liwan.integration.connection'].search([
        ('company_id', '=', request.env.company.id), ('provider', '=', 'turnstile'), ('state', '=', 'connected'),
    ], order='id', limit=1)
    verify_human(key, token, connection)


class HumanCheckTestController(http.Controller):

    @integration_route(f'{HUMAN}/<int:record_id>', scope='test_keys.bound', methods=['POST'], cors=True)
    def human(self, record_id, token='', **_):
        check_human(record_id, token)
        return {'id': record_id}

    @integration_route(f'{HUMAN_REPLAYED}/<int:record_id>', scope='test_keys.bound', methods=['POST'], cors=True)
    def human_replayed(self, record_id, token='', **_):
        """A refused check whose request then fails once with a serialization-style failure, so Odoo replays it."""
        try:
            check_human(record_id, token)
        except ApiError:
            HUMAN_ATTEMPTS.append(1)
            if len(HUMAN_ATTEMPTS) == 1:
                msg = 'forced replay'
                raise ConcurrencyError(msg) from None
            raise
        return {'id': record_id}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsHumanCheck(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.connection = self.env['liwan.integration.connection'].create({
            'company_id': self.env.company.id, 'provider': 'turnstile', 'external_id': SITE_KEY, 'state': 'connected',
        })
        self.connection._liwan_store_secrets({'secret_key': SECRET_KEY})
        _key, self.value = self.make_publishable()

    def check(self, token='tok', **headers):
        return self.call(
            f'{HUMAN}/{self.intake.id}', self.value, headers={'Origin': ORIGIN, **headers}, body={'token': token},
        )

    def assertCheckFailed(self, response):
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'human_check')

    def test_a_passed_check_for_an_allowed_host_lets_the_request_through(self):
        with patch(VERIFY, return_value=verdict()):
            response = self.check()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'id': self.intake.id})
        with patch(VERIFY, return_value=verdict(success=False)):
            self.assertCheckFailed(self.check())

    def test_a_hostname_outside_the_allowed_origins_fails(self):
        for hostname in ('evil.example.com', 'example.com', ''):
            with self.subTest(hostname=hostname), patch(VERIFY, return_value=verdict(hostname)):
                self.assertCheckFailed(self.check())

    def test_no_token_no_connection_and_a_down_provider_fail_closed(self):
        with patch(VERIFY, side_effect=ProviderError('down', retryable=True)):
            self.assertCheckFailed(self.check())
        with patch(VERIFY, return_value=verdict()) as verify:
            self.assertCheckFailed(self.check(token=''))
            with patch.object(type(self.connection), '_liwan_access', side_effect=UserError('closed')):
                self.assertCheckFailed(self.check())
            self.connection.state = 'disabled'
            self.assertCheckFailed(self.check())
        verify.assert_not_called()

    def test_an_access_without_a_secret_key_fails_closed(self):
        access = {'external_id': SITE_KEY, 'app_id': None}
        with patch.object(type(self.connection), '_liwan_access', return_value=access), \
                patch(VERIFY, return_value=verdict()) as verify:
            self.assertCheckFailed(self.check())
        verify.assert_not_called()

    def test_a_replayed_request_keeps_a_refused_verdict(self):
        HUMAN_ATTEMPTS.clear()
        with patch(VERIFY, side_effect=[verdict(success=False), verdict()]) as verify:
            response = self.call(
                f'{HUMAN_REPLAYED}/{self.intake.id}', self.value, headers={'Origin': ORIGIN}, body={'token': 'tok'},
            )
        self.assertCheckFailed(response)
        self.assertEqual(len(HUMAN_ATTEMPTS), 2, 'the request was replayed once')
        verify.assert_called_once()

    def test_an_unexpected_failure_is_logged_by_class_only(self):
        with patch(VERIFY, side_effect=RuntimeError(SECRET_KEY)), self.assertLogs(LOGGER, 'WARNING') as logs:
            self.assertCheckFailed(self.check())
        self.assertEqual(len(logs.output), 1)
        self.assertIn('RuntimeError', logs.output[0])
        self.assertNotIn(SECRET_KEY, logs.output[0])

    def test_the_check_passes_the_secret_the_token_and_the_client_address(self):
        with patch(VERIFY, return_value=verdict()) as verify:
            self.assertEqual(self.check().status_code, 200)
        verify.assert_called_once_with(SECRET_KEY, 'tok', '127.0.0.1')

    def test_on_the_shared_stack_the_check_passes_the_address_the_guard_relays(self):
        with patch.dict(os.environ, {'LIWAN_TENANCY_MODE': 'shared'}), patch(VERIFY, return_value=verdict()) as verify:
            self.assertEqual(self.check(**{'X-Liwan-Client-Ip': '203.0.113.9'}).status_code, 200)
        verify.assert_called_once_with(SECRET_KEY, 'tok', '203.0.113.9')
