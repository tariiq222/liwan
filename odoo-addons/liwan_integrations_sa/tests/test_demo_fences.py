# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace reaches no provider: no probe, authorization, token exchange or refresh, and no provider read."""
import os
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import (
    CLIENT_KEY,
    CLIENT_SECRET,
    REDIRECT_URI,
    LiwanIntegrationsCase,
    grant,
)
from .test_integrations_twilio import answer
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

CONNECTIONS = '/api/v1/integrations/connections'
TEMPLATES = '/api/v1/integrations/messaging/templates'
AVAILABLE_NUMBERS = '/api/v1/integrations/senders/available'
START = '/api/v1/integrations/oauth/tiktok/start'
STATE_FIELDS = ['state', 'status_message', 'last_checked', 'label']
# One connection of every keys provider the service defines.
KEYS_CONNECTIONS = {
    'meta': ('123456789012345', {'access_token': 'EAAB-demo-token', 'app_secret': 'demo-app-secret'}),
    'twilio': ('AC' + '0' * 32, {'auth_token': 'demo-auth-token'}),
    'unifonic': ('demo-app', {'app_sid': 'demo-app-sid'}),
    'turnstile': ('demo-site-key', {'secret_key': 'demo-secret-key'}),
}


@tagged('post_install', '-at_install', 'liwan')
class TestDemoFences(LiwanIntegrationsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, {
            'LIWAN_TIKTOK_CLIENT_KEY': CLIENT_KEY,
            'LIWAN_TIKTOK_CLIENT_SECRET': CLIENT_SECRET,
            'LIWAN_TIKTOK_REDIRECT_URI': REDIRECT_URI,
        })
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)

    def setUp(self):
        super().setUp()
        self.login(self.admin)

    def make_demo(self):
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        self.env.flush_all()
        self.env.cr.execute("""
            UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane',
                valid_until=NULL, commercial_valid_until=NULL, is_demo=true WHERE id=%s
        """, [self.env.ref('liwan_platform.tenant_profile').id])
        self.env.invalidate_all()

    def make_keys(self, provider):
        external_id, secrets = KEYS_CONNECTIONS[provider]
        connection = self.env['liwan.integration.connection'].create({'provider': provider, 'external_id': external_id})
        connection._liwan_store_secrets(secrets)
        return connection

    def patch_transport(self, response=None):
        """The three ``requests`` calls every provider module goes through; the test client uses a session of its own."""
        mocks = []
        for verb in ('get', 'post', 'request'):
            patcher = patch.object(requests, verb, return_value=response or answer(200, {}))
            mocks.append(patcher.start())
            self.addCleanup(patcher.stop)
        return mocks

    def assertUnreached(self, mocks):
        for transport in mocks:
            transport.assert_not_called()

    def assertRefused(self, callback):
        with self.assertRaises(LiwanAccessRule) as caught:
            callback()
        self.assertEqual((caught.exception.code, caught.exception.status), ('demo_external_disabled', 403))

    def test_a_demo_probes_no_provider_and_keeps_the_stored_state(self):
        self.make_demo()
        transport = self.patch_transport()
        connections = [self.make_keys(provider) for provider in KEYS_CONNECTIONS] + [self.make_tiktok()]
        for connection in connections:
            with self.subTest(provider=connection.provider):
                stored = connection.read(STATE_FIELDS)
                self.assertRefused(connection._liwan_test)
                self.assertRefused(lambda connection=connection: connection._liwan_test(resume=True))
                self.assertEqual(connection.read(STATE_FIELDS), stored)
        self.assertUnreached(transport)

    def test_a_paid_tenant_still_probes(self):
        get, _post, _request = self.patch_transport(answer(200, {'name': 'Acme'}))
        connection = self.make_keys('meta')
        self.assertTrue(connection._liwan_test())
        self.assertEqual((connection.state, connection.label), ('connected', 'Acme'))
        get.assert_called_once()

    def test_a_demo_refreshes_no_token_and_marks_nothing(self):
        connection = self.make_tiktok(grant(expires_in=timedelta(minutes=-1)))
        self.make_demo()
        transport = self.patch_transport()
        stored = connection.read(STATE_FIELDS)
        self.assertRefused(lambda: connection._liwan_access('test.tiktok'))
        self.assertRefused(connection._liwan_test)
        self.assertEqual(connection.read(STATE_FIELDS), stored)
        self.assertUnreached(transport)

    def test_a_paid_tenant_still_refreshes(self):
        connection = self.make_tiktok(grant(expires_in=timedelta(minutes=-1)))
        _get, _post, request = self.patch_transport(answer(200, {'code': 40001, 'message': 'refused'}))
        self.assertFalse(connection._liwan_test())
        request.assert_called_once()

    def test_a_demo_starts_and_completes_no_authorization(self):
        self.make_demo()
        transport = self.patch_transport()
        self.assertRefused(lambda: self.env['liwan.integration.connection']._liwan_oauth_config_of('tiktok'))
        self.assertError(self.url_open(START, json={'uses': ['test.tiktok']}), 403, 'demo_external_disabled')
        callback = self.url_open('/api/v1/integrations/oauth/tiktok/callback?code=c&state=s', allow_redirects=False)
        self.assertEqual(callback.status_code, 302, callback.text)
        self.assertIn('error=', callback.headers['Location'])
        self.assertUnreached(transport)

    def test_a_demo_reads_its_connections_and_no_provider(self):
        connection = self.make_keys('twilio')
        self.make_demo()
        transport = self.patch_transport()
        for url in ('/api/v1/integrations/providers', CONNECTIONS, f'{CONNECTIONS}/{connection.id}'):
            with self.subTest(url=url):
                response = self.url_open(url)
                self.assertEqual(response.status_code, 200, response.text)
        for url in (TEMPLATES, AVAILABLE_NUMBERS):
            with self.subTest(url=url):
                self.assertError(self.url_open(f'{url}?connection_id={connection.id}'), 403, 'demo_external_disabled')
        self.assertUnreached(transport)

    def test_a_paid_tenant_reads_the_provider(self):
        connection = self.make_keys('twilio')
        _get, _post, request = self.patch_transport()
        for url in (TEMPLATES, AVAILABLE_NUMBERS):
            with self.subTest(url=url):
                request.reset_mock()
                response = self.url_open(f'{url}?connection_id={connection.id}')
                self.assertEqual(response.status_code, 200, response.text)
                request.assert_called()

    def make_number_sender(self, connection, channel):
        return self.env['liwan.integration.sender'].create({
            'connection_id': connection.id, 'channel': channel, 'kind': 'number', 'value': '+15005550006',
        })

    def test_a_demo_creates_and_writes_a_number_sender_without_the_provider(self):
        connection = self.make_keys('twilio')
        self.make_demo()
        transport = self.patch_transport()
        for channel in ('sms', 'voice'):
            with self.subTest(channel=channel):
                sender = self.make_number_sender(connection, channel)
                sender.write({'value': '+15005550007'})
                self.assertEqual(sender.value, '+15005550007')
        self.assertUnreached(transport)

    def test_a_paid_tenant_still_checks_a_number_sender_on_the_account(self):
        connection = self.make_keys('twilio')
        _get, _post, request = self.patch_transport()
        for channel in ('sms', 'voice'):
            with self.subTest(channel=channel), self.assertRaises(ValidationError), self.env.cr.savepoint():
                request.reset_mock()
                self.make_number_sender(connection, channel)
            request.assert_called()
