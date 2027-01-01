# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The human check a route of a publishable key runs (``controllers/human_check.py``), through a route of this file."""
from unittest.mock import patch

from odoo import http
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_integration_keys_auth import (
    ORIGIN,
    TURNSTILE_SECRET,
    VERIFY,
    IntegrationKeyCase,
    human_verdict,
)
from odoo.addons.liwan_integrations_sa.controllers.human_check import verify_human
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.controllers.site_guard import integration_site
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

HUMAN = '/api/v1/integration/test/human'
LOGGER = 'odoo.addons.liwan_integrations_sa.controllers.human_check'


class HumanCheckTestController(http.Controller):

    @integration_route(HUMAN, scope='test_keys.bound', methods=['POST'], cors=True)
    def human(self, token='', **_):
        site = integration_site()
        verify_human(integration_key(), token, site.human_check_connection_id)
        return {'id': site.id}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsHumanCheck(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.connection = self.make_turnstile()
        _key, self.value = self.make_publishable()
        self.site.human_check_connection_id = self.connection

    def check(self, token='tok'):
        return self.call(HUMAN, self.value, headers={'Origin': ORIGIN}, body={'token': token})

    def assertCheckFailed(self, response):
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'human_check')

    def test_a_passed_check_for_an_allowed_host_lets_the_request_through(self):
        with patch(VERIFY, return_value=human_verdict()):
            response = self.check()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'id': self.site.id})
        with patch(VERIFY, return_value=human_verdict(success=False)):
            self.assertCheckFailed(self.check())

    def test_a_hostname_outside_the_allowed_origins_fails(self):
        for hostname in ('evil.example.com', 'example.com', ''):
            with self.subTest(hostname=hostname), patch(VERIFY, return_value=human_verdict(hostname)):
                self.assertCheckFailed(self.check())

    def test_no_token_no_connection_and_a_down_provider_fail_closed(self):
        with patch(VERIFY, side_effect=ProviderError('down', retryable=True)):
            self.assertCheckFailed(self.check())
        with patch(VERIFY, return_value=human_verdict()) as verify:
            self.assertCheckFailed(self.check(token=''))
            with patch.object(type(self.connection), '_liwan_access', side_effect=UserError('closed')):
                self.assertCheckFailed(self.check())
            self.connection.state = 'disabled'
            self.assertCheckFailed(self.check())
        verify.assert_not_called()

    def test_an_unexpected_failure_is_logged_by_class_only(self):
        with patch(VERIFY, side_effect=RuntimeError(TURNSTILE_SECRET)), self.assertLogs(LOGGER, 'WARNING') as logs:
            self.assertCheckFailed(self.check())
        self.assertEqual(len(logs.output), 1)
        self.assertIn('RuntimeError', logs.output[0])
        self.assertNotIn(TURNSTILE_SECRET, logs.output[0])

    def test_the_check_passes_the_secret_the_token_and_the_client_address(self):
        with patch(VERIFY, return_value=human_verdict()) as verify:
            self.assertEqual(self.check().status_code, 200)
        verify.assert_called_once_with(TURNSTILE_SECRET, 'tok', '127.0.0.1')
