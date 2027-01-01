# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The human check a route of a publishable key runs (``controllers/human_check.py``), through a route of this file."""
import os
from unittest.mock import patch

from odoo import http
from odoo.exceptions import ConcurrencyError, UserError
from odoo.tests import tagged

from .test_integration_keys_auth import (
    ORIGIN,
    TURNSTILE_SECRET,
    TURNSTILE_SITE_KEY,
    VERIFY,
    IntegrationKeyCase,
    human_verdict,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_integrations_sa.controllers.human_check import verify_human
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.controllers.site_guard import integration_site
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

HUMAN = '/api/v1/integration/test/human'
HUMAN_REPLAYED = '/api/v1/integration/test/human-replayed'
HUMAN_ATTEMPTS = []
LOGGER = 'odoo.addons.liwan_integrations_sa.controllers.human_check'


def check_human(token):
    site = integration_site()
    verify_human(integration_key(), token, site.human_check_connection_id)
    return site


class HumanCheckTestController(http.Controller):

    @integration_route(HUMAN, scope='test_keys.bound', methods=['POST'], cors=True)
    def human(self, token='', **_):
        return {'id': check_human(token).id}

    @integration_route(HUMAN_REPLAYED, scope='test_keys.bound', methods=['POST'], cors=True)
    def human_replayed(self, token='', **_):
        """A refused check whose request then fails once with a serialization-style failure, so Odoo replays it."""
        try:
            site = check_human(token)
        except ApiError:
            HUMAN_ATTEMPTS.append(1)
            if len(HUMAN_ATTEMPTS) == 1:
                msg = 'forced replay'
                raise ConcurrencyError(msg) from None
            raise
        return {'id': site.id}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsHumanCheck(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.connection = self.make_turnstile()
        _key, self.value = self.make_publishable()
        self.site.human_check_connection_id = self.connection

    def check(self, token='tok', **headers):
        return self.call(HUMAN, self.value, headers={'Origin': ORIGIN, **headers}, body={'token': token})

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

    def test_an_access_without_a_secret_key_fails_closed(self):
        access = {'external_id': TURNSTILE_SITE_KEY, 'app_id': None}
        with patch.object(type(self.connection), '_liwan_access', return_value=access), \
                patch(VERIFY, return_value=human_verdict()) as verify:
            self.assertCheckFailed(self.check())
        verify.assert_not_called()

    def test_a_replayed_request_keeps_a_refused_verdict(self):
        HUMAN_ATTEMPTS.clear()
        with patch(VERIFY, side_effect=[human_verdict(success=False), human_verdict()]) as verify:
            response = self.call(
                HUMAN_REPLAYED, self.value, headers={'Origin': ORIGIN}, body={'token': 'tok'},
            )
        self.assertCheckFailed(response)
        self.assertEqual(len(HUMAN_ATTEMPTS), 2, 'the request was replayed once')
        verify.assert_called_once()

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

    def test_on_the_shared_stack_the_check_passes_the_address_the_guard_relays(self):
        with patch.dict(os.environ, {'LIWAN_TENANCY_MODE': 'shared'}), patch(VERIFY, return_value=human_verdict()) as verify:
            self.assertEqual(self.check(**{'X-Liwan-Client-Ip': '203.0.113.9'}).status_code, 200)
        verify.assert_called_once_with(TURNSTILE_SECRET, 'tok', '203.0.113.9')
