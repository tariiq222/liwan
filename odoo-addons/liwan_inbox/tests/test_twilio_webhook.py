# Part of Odoo. See LICENSE file for full copyright and licensing details.
from copy import deepcopy
from unittest.mock import Mock, patch

from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import twilio_sender
from odoo.addons.liwan_integrations_sa.providers.twilio import client

ACCOUNT = 'AC' + 'a' * 32
SENDER = 'XE' + 'b' * 32
TOKEN = 'twilio-auth-token-0123456789'
NUMBER = '+966501234567'
CALLBACK = 'https://liwan.test/api/v1/inbox/hooks/whatsapp'
CHANNELS = '/api/v1/inbox/channels'


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioWebhook(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twilio = cls.env['liwan.integration.connection'].create({
            'provider': 'twilio', 'external_id': ACCOUNT, 'state': 'connected',
        })
        cls.twilio._liwan_store_secrets({'auth_token': TOKEN})

    def setUp(self):
        super().setUp()
        self.sender = {
            'sid': SENDER, 'sender_id': f'whatsapp:{NUMBER}', 'status': 'ONLINE',
            'profile': {'name': 'Business'}, 'properties': {},
            'webhook': {'callback_url': '', 'callback_method': None, 'fallback_url': 'https://fallback.example.test/hook'},
        }
        self.writes = []
        self.readback = None
        self.update_response = None
        self.update_status = 200
        request_patch = patch.object(client.requests, 'request', side_effect=self.provider_request)
        self.http = request_patch.start()
        self.addCleanup(request_patch.stop)
        self.login(self.manager)

    def provider_request(self, method, url, **options):
        self.assertEqual(options['auth'], (ACCOUNT, TOKEN))
        self.assertFalse(options['allow_redirects'])
        if method == 'GET' and url == twilio_sender.SENDERS_URL:
            body = {'senders': [deepcopy(self.sender)], 'meta': {'next_page_url': None}}
        else:
            self.assertEqual(url, f'https://messaging.twilio.com/v2/Channels/Senders/{SENDER}')
            if method == 'POST':
                self.writes.append(deepcopy(options['json']))
                self.sender['webhook'] = deepcopy(options['json']['webhook'])
                body = self.update_response if self.update_response is not None else deepcopy(self.sender)
                return Mock(status_code=self.update_status, json=Mock(return_value=body))
            self.assertEqual(method, 'GET')
            body = self.readback if self.writes and self.readback is not None else deepcopy(self.sender)
        return Mock(status_code=200, json=Mock(return_value=body))

    def create_sender(self):
        result = self.api('POST', CHANNELS, {
            'name': 'Twilio inbound registration', 'kind': 'whatsapp',
            'connection_id': self.twilio.id, 'phone_number_id': NUMBER,
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['state'], 'draft')
        self.assertEqual(self.writes, [], 'Saving the draft must never register a webhook')
        return self.env['liwan.inbox.channel'].browse(result.json()['id'])

    def activate(self, channel):
        response = self.api('POST', f'{CHANNELS}/{channel.id}/test', {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(TOKEN, response.text)
        return response.json()

    def test_explicit_activation_registers_and_confirms_the_missing_inbound_webhook(self):
        channel = self.create_sender()
        self.assertEqual(self.activate(channel)['state'], 'connected')
        self.assertEqual(self.writes, [{'webhook': {
            'callback_url': CALLBACK, 'callback_method': 'POST', 'fallback_url': 'https://fallback.example.test/hook',
        }}])
        self.assertEqual(self.http.call_args.args, ('GET', f'https://messaging.twilio.com/v2/Channels/Senders/{SENDER}'))
        self.assertEqual(self.activate(channel)['state'], 'connected')
        self.assertEqual(len(self.writes), 1, 'Retesting the matching webhook must not write again')

    def test_existing_matching_webhook_needs_no_provider_write(self):
        self.sender['webhook'].update(callback_url=CALLBACK, callback_method='POST')
        self.assertEqual(self.activate(self.create_sender())['state'], 'connected')
        self.assertEqual(self.writes, [])

    def test_another_destination_is_never_overwritten_or_exposed(self):
        self.sender['webhook']['callback_url'] = f'https://other.example.test/hook?secret={TOKEN}'
        result = self.activate(self.create_sender())
        self.assertEqual(result['state'], 'draft')
        self.assertTrue(result['last_error'])
        self.assertEqual(self.writes, [])

    def test_matching_url_with_wrong_method_is_corrected(self):
        self.sender['webhook'].update(callback_url=CALLBACK, callback_method='GET')
        self.assertEqual(self.activate(self.create_sender())['state'], 'connected')
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0]['webhook']['callback_method'], 'POST')

    def test_failed_readback_never_connects_or_gets_repaired_by_health_cron(self):
        self.readback = deepcopy(self.sender)
        channel = self.create_sender()
        self.assertEqual(self.activate(channel)['state'], 'draft')
        self.env['liwan.inbox.channel']._liwan_run_health()
        self.assertEqual(channel.state, 'draft')
        self.assertEqual(len(self.writes), 1)

    def test_unconfigured_health_refresh_never_registers_or_promotes_the_channel(self):
        channel = self.create_sender()
        channel.state = 'error'
        channel._liwan_refresh_health()
        self.assertEqual(channel.state, 'error')
        self.assertEqual(self.writes, [])

    def test_refused_update_is_safe_and_disabled_channel_stays_disabled(self):
        channel = self.create_sender()
        channel.state = 'disabled'
        self.update_status = 403
        self.update_response = {'message': f'Twilio denied {TOKEN}', 'code': 20003}
        result = self.activate(channel)
        self.assertEqual(result['state'], 'disabled')
        self.assertTrue(result['last_error'])
        self.assertEqual(len(self.writes), 1)

    def test_invalid_sender_update_identity_never_connects(self):
        self.update_response = {**self.sender, 'sid': 'XE' + 'c' * 32}
        self.assertEqual(self.activate(self.create_sender())['state'], 'draft')

    def test_invalid_sender_readback_identity_never_connects(self):
        self.readback = {**self.sender, 'sender_id': 'whatsapp:+966500000000'}
        self.assertEqual(self.activate(self.create_sender())['state'], 'draft')

    def test_malformed_webhook_is_refused_without_writing(self):
        channel = self.create_sender()
        for webhook in ([], 'invalid', {'callback_url': 123}, {'callback_url': []}, {'callback_url': 0}, {'callback_method': False},
                        {'callback_url': ['https://other.test']}):
            with self.subTest(webhook=webhook):
                self.sender['webhook'] = webhook
                self.assertEqual(self.activate(channel)['state'], 'draft')
        self.assertEqual(self.writes, [])

    def test_offline_sender_and_disabled_account_cannot_register(self):
        channel = self.create_sender()
        self.sender['status'] = 'OFFLINE'
        self.assertEqual(self.activate(channel)['state'], 'draft')
        self.sender['status'] = 'ONLINE'
        self.twilio.state = 'disabled'
        self.assertEqual(self.activate(channel)['state'], 'draft')
        self.assertEqual(self.writes, [])

    def test_activation_rejects_non_public_https_origins_without_writing(self):
        channel = self.create_sender()
        for origin in (
            'http://liwan.test', 'https://localhost', 'https://127.0.0.1', 'https://[::1]',
            'https://192.168.1.20', 'https://workspace.local', 'https://user:pass@liwan.test',
            'https://liwan.test/path', 'https://liwan.test?query=1', 'https://liwan.test#fragment',
            'https://liwan.test:invalid', 'https://liwan.test:0', 'https://liwan.test?', 'https://liwan.test#', 'https://@liwan.test',
        ):
            with self.subTest(origin=origin), patch.object(type(channel), 'get_base_url', return_value=origin):
                self.assertEqual(self.activate(channel)['state'], 'draft')
        self.assertEqual(self.writes, [])

    def test_rejected_local_activation_never_changes_the_provider(self):
        company = self.env['res.company'].create({'name': 'Other inbound owner'})
        self.make_channel(phone_id='180000000001', business_account_id='480000000001',
                          owner_company_id=company.id, display_phone_number=NUMBER)
        channel = self.create_sender()
        response = self.api('POST', f'{CHANNELS}/{channel.id}/test', {})
        self.assertError(response, 422, 'invalid')
        self.assertEqual(channel.state, 'draft')
        self.assertEqual(self.writes, [])

    def test_activation_enforces_the_existing_destination_writer_guard(self):
        channel = self.create_sender()
        denied = LiwanAccessRule('forbidden', 'Destination is not owned by this session.', status=403)
        with patch.object(type(channel), '_liwan_require_destination_writer', side_effect=denied):
            response = self.api('POST', f'{CHANNELS}/{channel.id}/test', {})
        self.assertError(response, 403, 'forbidden')
        self.assertEqual(channel.state, 'draft')
        self.assertEqual(self.writes, [])

    def test_previously_connected_channel_keeps_normal_error_handling(self):
        self.sender['webhook'].update(callback_url=CALLBACK, callback_method='POST')
        channel = self.create_sender()
        self.assertEqual(self.activate(channel)['state'], 'connected')
        self.sender['webhook']['callback_url'] = 'https://other.example.test/hook'
        self.assertEqual(self.activate(channel)['state'], 'error')
        self.assertEqual(self.writes, [])

    def test_malformed_sender_update_response_never_connects(self):
        channel = self.create_sender()
        for payload in ({}, [], {'sid': SENDER, 'sender_id': f'whatsapp:{NUMBER}', 'account_sid': 'AC' + 'c' * 32}):
            with self.subTest(payload=payload):
                self.sender['webhook'] = {}
                self.update_response = payload
                self.assertEqual(self.activate(channel)['state'], 'draft')

    def test_readback_must_confirm_the_sender_is_still_online(self):
        self.readback = {**self.sender, 'status': 'OFFLINE', 'webhook': {'callback_url': CALLBACK, 'callback_method': 'POST'}}
        self.assertEqual(self.activate(self.create_sender())['state'], 'draft')

    def test_registration_preserves_explicit_auxiliary_settings_and_omits_nulls(self):
        self.sender['webhook'] = {
            'callback_url': None, 'callback_method': None,
            'fallback_url': 'https://fallback.example.test/hook', 'fallback_method': 'GET',
            'status_callback_url': 'https://status.example.test/hook', 'status_callback_method': 'POST',
            'provider_read_only': 'not an update field',
        }
        self.assertEqual(self.activate(self.create_sender())['state'], 'connected')
        self.assertEqual(self.writes, [{'webhook': {
            'callback_url': CALLBACK, 'callback_method': 'POST',
            'fallback_url': 'https://fallback.example.test/hook', 'fallback_method': 'GET',
            'status_callback_url': 'https://status.example.test/hook', 'status_callback_method': 'POST',
        }}])

    def test_registration_accepts_null_auxiliary_settings_without_posting_them(self):
        self.sender['webhook'] = {
            'callback_url': None, 'callback_method': None, 'fallback_url': None,
            'fallback_method': None, 'status_callback_url': None, 'status_callback_method': None,
        }
        self.assertEqual(self.activate(self.create_sender())['state'], 'connected')
        self.assertEqual(self.writes, [{'webhook': {'callback_url': CALLBACK, 'callback_method': 'POST'}}])

    def test_connected_health_and_direct_provider_reads_never_change_the_webhook(self):
        channel = self.create_sender()
        channel.state = 'connected'
        channel._liwan_refresh_health()
        self.assertEqual(channel.state, 'connected')
        channel.state = 'error'
        channel._liwan_fetch_health()
        self.assertEqual(channel.state, 'error')
        self.assertEqual(self.writes, [])

    def test_malformed_online_status_is_a_safe_setup_failure(self):
        channel = self.create_sender()
        self.sender['status'] = []
        self.assertEqual(self.activate(channel)['state'], 'draft')
        self.assertEqual(self.writes, [])

    def test_malformed_sender_directory_is_a_safe_validation_failure(self):
        for page in ({'senders': 1}, {'senders': [], 'meta': []}, {'senders': None}):
            with self.subTest(page=page), patch.object(client.requests, 'request', return_value=Mock(
                status_code=200, json=Mock(return_value=page),
            )):
                response = self.api('POST', CHANNELS, {
                    'name': 'Invalid sender list', 'kind': 'whatsapp',
                    'connection_id': self.twilio.id, 'phone_number_id': NUMBER,
                })
                self.assertError(response, 422, 'invalid')
                self.assertNotIn(TOKEN, response.text)
        self.assertEqual(self.writes, [])

    def test_repeated_failed_draft_activation_does_not_repeat_the_failure_alert(self):
        self.sender['webhook']['callback_url'] = 'https://other.example.test/hook'
        channel = self.create_sender()
        for _attempt in range(2):
            self.assertEqual(self.activate(channel)['state'], 'draft')
        self.assertEqual(channel.alert_ids.mapped('kind'), ['connection_failed'])
        self.assertFalse(channel._liwan_route().send)
        self.assertEqual(self.writes, [])
