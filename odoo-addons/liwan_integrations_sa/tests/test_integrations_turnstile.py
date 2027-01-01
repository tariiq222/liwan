# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cloudflare Turnstile as a provider of the service, its one use and what the integration key identity may read of it."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LiwanIntegrationsCase
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

CONNECTIONS = '/api/v1/integrations/connections'
SITE_KEY = '0x4AAAAAAA-site-key-0123'
SECRET_KEY = 'turnstile-secret-key-0123456789'
VERIFY = 'odoo.addons.liwan_integrations_sa.providers.turnstile.verify'


def verdict(*error_codes):
    """Cloudflare's answer to the probe token: always a refusal, whose code says whether the secret was understood."""
    return {'success': False, 'hostname': '', 'error_codes': error_codes}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsTurnstile(LiwanIntegrationsCase):

    def make_turnstile(self, company=None, state='connected'):
        connection = self.env['liwan.integration.connection'].create({
            'company_id': (company or self.env.company).id, 'provider': 'turnstile', 'external_id': SITE_KEY, 'state': state,
        })
        connection._liwan_store_secrets({'secret_key': SECRET_KEY})
        return connection

    def test_turnstile_is_a_provider_and_a_use_of_this_service(self):
        registry = self.env['liwan.integration.registry']
        provider = registry._liwan_provider_map()['turnstile']
        self.assertEqual(
            (provider['auth'], provider['secrets'], provider['owner']), ('keys', ('secret_key',), 'liwan_integrations_sa'),
        )
        use = registry._liwan_use_map()['turnstile.human_check']
        self.assertEqual(
            (use['provider'], use['owner'], use['feature_key']), ('turnstile', 'liwan_integrations_sa', 'integrations.enabled'),
        )
        access = self.make_turnstile()._liwan_access('turnstile.human_check')
        self.assertEqual((access['external_id'], access['secret_key']), (SITE_KEY, SECRET_KEY))

    def test_the_old_use_key_is_gone(self):
        self.assertNotIn('crm.turnstile', self.env['liwan.integration.registry']._liwan_use_map())
        with self.assertRaisesRegex(UserError, 'not registered'):
            self.make_turnstile()._liwan_access('crm.turnstile')

    def test_the_generic_probe_serves_turnstile(self):
        connection = self.make_turnstile(state='pending')
        with patch(VERIFY, return_value=verdict('invalid-input-response')) as verify:
            self.assertTrue(connection._liwan_test())
        self.assertEqual(verify.call_args.args[0], SECRET_KEY)
        self.assertEqual((connection.state, connection.label), ('connected', 'Cloudflare Turnstile'))
        with patch(VERIFY, return_value=verdict('invalid-input-secret')):
            self.assertFalse(connection._liwan_test())
        self.assertEqual(connection.state, 'error')
        with patch(VERIFY, side_effect=ProviderError('down', retryable=True)):
            self.assertFalse(connection._liwan_test())

    def test_a_manager_connects_turnstile_through_the_connection_route(self):
        self.login(self.admin)
        body = {'provider': 'turnstile', 'external_id': SITE_KEY, 'secrets': {'secret_key': SECRET_KEY}}
        with patch(VERIFY, return_value=verdict('invalid-input-response')):
            response = self.api('POST', CONNECTIONS, body)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual((response.json()['provider'], response.json()['state']), ('turnstile', 'connected'))
        self.assertNoSecrets(response, SECRET_KEY)

    def test_the_identity_reads_only_the_connected_turnstile_connection_of_its_company(self):
        connection = self.make_turnstile()
        self.make_meta()
        self.make_turnstile(self.env['res.company'].create({'name': 'Turnstile company B'}))
        machine = self.env(user=self.env.ref(INTEGRATION_USER), context={'allowed_company_ids': self.env.company.ids})
        Connection, Secret = machine['liwan.integration.connection'], machine['liwan.integration.secret']
        self.assertEqual(Connection.search([]), connection)
        self.assertEqual(Connection._liwan_for_use('turnstile.human_check'), connection)
        self.assertEqual(Secret.search([]).connection_id, connection)
        for state in ('pending', 'error', 'disabled'):
            with self.subTest(state=state):
                connection.state = state
                self.assertFalse(Connection.search([]))
                self.assertFalse(Secret.search([]))
