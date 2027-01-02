# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace calls no provider and no relay, while its sample rows are created and read as usual."""
import os
from contextlib import contextmanager
from unittest.mock import patch

import requests

from odoo.tests import tagged

from . import whatsapp_payloads as wa
from .catalog_common import meta_response
from .common import LiwanInboxCase
from .test_media_fetch import fetch_when_due
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

REFUSAL = 'demo_external_disabled'
CHANNELS = '/api/v1/inbox/channels'
TWILIO_SID = 'AC' + 'b' * 32
TWILIO_NUMBER = '+966501230000'
RELAY = {'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_TIKTOK_RELAY_TOKEN': 'test-only-relay-token'}


@tagged('post_install', '-at_install', 'liwan')
class TestDemoFences(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tiktok = cls.make_tiktok_channel()
        cls.twilio = cls.env['liwan.integration.connection'].create({
            'provider': 'twilio', 'external_id': TWILIO_SID, 'state': 'connected',
        })
        cls.twilio._liwan_store_secrets({'auth_token': 'test-only-twilio-token'})

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key=INBOX_FEATURE, enabled=True)

    def make_demo(self):
        """Turn the tenant into a sealed demo (no expiry, so it stays active), as the template builder does."""
        self.set_mode('saas')
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'is_demo': True})
        self.env.flush_all()

    @contextmanager
    def transports(self):
        """Every outward transport of the addon, answering an empty success; yields the two mocks."""
        answer = meta_response()
        with (
            patch.dict(os.environ, RELAY),
            patch.object(requests, 'request', return_value=answer) as request,
            patch.object(requests, 'get', return_value=answer) as get,
        ):
            yield request, get

    def assertNoCall(self, mocks):
        for mock in mocks:
            mock.assert_not_called()

    def assertRefused(self, call):
        with self.assertRaises(LiwanAccessRule) as refusal, self.env.cr.savepoint():
            call()
        self.assertEqual((refusal.exception.code, refusal.exception.status), (REFUSAL, 403))

    def make_twilio_channel(self):
        return self.env['liwan.inbox.channel'].create({
            'name': 'Twilio sender', 'phone_number_id': TWILIO_NUMBER, 'connection_id': self.twilio.id,
        })

    def make_catalog(self):
        return self.env['liwan.inbox.catalog'].create({
            'business_account_id': self.channel.connection_id.external_id, 'meta_catalog_id': '300000000001',
            'name': 'Shop', 'brand': 'Acme',
        })

    def test_sample_channels_are_created_without_asking_any_provider(self):
        self.make_demo()
        with self.transports() as mocks:
            meta = self.make_channel(phone_id='100000000002', business_account_id='200000000002')
            twilio = self.make_twilio_channel()
            linked = {'meta_connection_id': self.channel.connection_id.id, 'meta_phone_number_id': '180000000002'}
            twilio.write(linked)
            tiktok = self.make_tiktok_channel('business-open-id-2')
        self.assertNoCall(mocks)
        self.assertTrue(meta.exists() and tiktok.exists())
        self.assertEqual(twilio.meta_phone_number_id, linked['meta_phone_number_id'])

    def test_outside_a_demo_a_new_twilio_channel_is_validated_at_twilio(self):
        with self.transports() as (request, _get), self.assertRaises(Exception), self.env.cr.savepoint():
            self.make_twilio_channel()
        request.assert_called()

    def test_a_demo_probes_and_authorizes_no_provider(self):
        self.make_demo()
        twilio = self.make_twilio_channel()
        with self.transports() as mocks:
            for call in (
                self.channel._liwan_credentials, self.tiktok._liwan_credentials, twilio._liwan_twilio_access,
                self.channel._liwan_test_connection, self.tiktok._liwan_test_connection, twilio._liwan_test_connection,
                self.channel._liwan_refresh_sending,
                lambda: self.tiktok._liwan_tiktok_set_enabled('question', True),
            ):
                self.assertRefused(call)
        self.assertNoCall(mocks)
        self.assertEqual((self.channel.state, self.tiktok.state, twilio.state), ('connected', 'connected', 'draft'))

    def test_outside_a_demo_the_probe_reaches_the_provider(self):
        with self.transports() as (request, _get):
            self.channel._liwan_test_connection()
        request.assert_called()

    def test_a_demo_calls_no_relay(self):
        unbinding = self.env['liwan.inbox.tiktok.unbind'].create({'open_id': 'business-open-id-gone'})
        self.make_demo()
        with self.transports() as mocks:
            self.assertRefused(self.tiktok._liwan_tiktok_bind)
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        self.assertNoCall(mocks)
        self.assertTrue(unbinding.exists())
        self.assertFalse(self.tiktok.tiktok_bound)

    def test_outside_a_demo_the_account_is_bound_at_the_relay(self):
        with self.transports() as (request, _get):
            self.assertTrue(self.tiktok._liwan_tiktok_bind())
        request.assert_called_once()

    def test_a_demo_keeps_the_tiktok_welcome_rows_without_pushing_them(self):
        self.make_demo()
        with self.transports() as mocks:
            self.tiktok.welcome_enabled = True
            self.tiktok._liwan_set_auto_message('welcome', {'body': 'Welcome'})
            self.tiktok.welcome_enabled = False
        self.assertNoCall(mocks)
        self.assertEqual(self.tiktok._liwan_auto_message('welcome').body, 'Welcome')

    def test_outside_a_demo_a_disabled_welcome_is_switched_off_at_tiktok(self):
        self.tiktok.write({'welcome_enabled': True, 'tiktok_welcome_id': 'am-welcome-1'})
        with self.transports() as (request, _get):
            request.return_value = meta_response(body={'code': 0, 'data': {}})
            self.tiktok.welcome_enabled = False
        request.assert_called_once()

    def receive_media(self):
        event = self.store_event(self.channel, wa.inbound_media())
        self.env['liwan.inbox.event']._liwan_run_events()
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', 'wamid.IMG1')])
        fetch_when_due(self.env, message)
        return event, message

    def test_a_delivery_in_a_demo_fetches_no_media(self):
        self.make_demo()
        with self.transports() as mocks:
            event, message = self.receive_media()
        self.assertNoCall(mocks)
        self.assertEqual(event.state, 'done', event.error)
        self.assertIn(REFUSAL, message.error)

    def test_outside_a_demo_a_delivery_fetches_its_media(self):
        with self.transports() as (request, _get):
            self.receive_media()
        request.assert_called()

    def test_demo_read_routes_answer_without_calling_a_provider(self):
        catalog = self.make_catalog()
        conversation = self.make_conversation()
        self.make_demo()
        twilio = self.make_twilio_channel()
        flow = self.env['liwan.inbox.flow'].create({
            'channel_id': self.channel.id, 'name': 'Sample form', 'provider_flow_id': '400000000001',
        })
        self.login(self.manager)
        with self.transports() as mocks:
            # A route whose whole purpose is a live provider call is refused.
            for path in (
                f'{CHANNELS}/{self.channel.id}/profile', f'{CHANNELS}/{twilio.id}/profile',
                f'/api/v1/inbox/flows/{flow.id}/preview',
            ):
                self.assertError(self.get(path), 403, REFUSAL)
            commerce = self.get(f'{CHANNELS}/{self.channel.id}/commerce')
            for path in (
                CHANNELS, f'{CHANNELS}/{self.channel.id}', f'{CHANNELS}/{twilio.id}', f'{CHANNELS}/{self.tiktok.id}',
                f'{CHANNELS}/{self.channel.id}/sending', f'/api/v1/inbox/conversations/{conversation.id}',
            ):
                response = self.get(path)
                self.assertEqual(response.status_code, 200, f'{path}: {response.text}')
        self.assertNoCall(mocks)
        self.assertEqual(commerce.status_code, 200, commerce.text)
        self.assertEqual(commerce.json()['catalog']['id'], catalog.id)

    def test_outside_a_demo_the_commerce_read_asks_meta(self):
        self.make_catalog()
        self.login(self.manager)
        with self.transports() as (request, _get):
            self.get(f'{CHANNELS}/{self.channel.id}/commerce')
        request.assert_called()
