# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import MagicMock, patch

import requests

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import LiwanIntegrationsCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa.providers import errors, unifonic

BASE = '/api/v1/integrations'
APP_NAME = 'Liwan SMS'
APP_SID = 'unifonic-app-sid-0123456789'
SENDER_NAME = 'LIWAN'
RECIPIENT = '+966501234567'
SEND_URL = 'https://el.cloud.unifonic.com/rest/SMS/messages'
PROBE_URL = 'https://el.cloud.unifonic.com/rest/SMS/Messages/GetMessagesDetails'
CREDENTIALS = {'app_sid': APP_SID}
TEMPLATE = 'HX' + 'b' * 32
MESSAGE = {
    'channel': 'sms', 'to': RECIPIENT, 'sender_kind': 'alphanumeric', 'sender_value': SENDER_NAME, 'body': 'hello',
    'content_sid': False, 'content_variables': False, 'status_callback': None,
}


def answer(status, payload):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


def accepted(message_id=42000348806924, status='Sent', units=1, success=True):
    data = {'MessageID': message_id, 'Status': status, 'NumberOfUnits': units, 'Recipient': RECIPIENT.lstrip('+')}
    return answer(200, {'success': success, 'message': '', 'errorCode': 'ER-00', 'data': data})


def refused(status, message, code):
    return answer(status, {'success': False, 'message': message, 'errorCode': code, 'data': {}})


def unifonic_http(*responses):
    """Patch every Unifonic HTTP call: no test opens a socket to Unifonic."""
    return patch.object(unifonic.requests, 'post', side_effect=list(responses))


@tagged('post_install', '-at_install', 'liwan')
class TestUnifonicProvider(LiwanIntegrationsCase):

    def test_unifonic_is_a_keys_provider_that_sends_sms_from_a_sender_name_and_takes_no_receipt(self):
        registry = self.env['liwan.integration.registry']
        provider = registry._liwan_provider_map()['unifonic']
        self.assertEqual(
            (provider['auth'], provider['secrets'], provider['webhook_secrets'], provider['generated_secrets'], provider['exclusive']),
            ('keys', ('app_sid',), (), (), False),
        )
        self.assertEqual(provider['capabilities'], ('messaging.send',))
        self.assertEqual(provider['sender_kinds'], {'sms': ('alphanumeric',)})
        use = registry._liwan_use_map()['unifonic.messaging']
        self.assertEqual((use['provider'], use['feature_key'], use['webhook_path']), ('unifonic', 'integrations.enabled', None))

    def test_sender_kinds_outside_the_channel_table_fail_the_registry(self):
        registry = type(self.env['liwan.integration.registry'])
        original = registry._liwan_provider_definitions
        for kinds in ({'sms': ('carrier_pigeon',)}, {'fax': ('number',)}, {'sms': ()}, ('sms',)):
            with self.subTest(kinds=kinds):
                self.patch(registry, '_liwan_provider_definitions', lambda model, kinds=kinds: tuple(
                    {**item, 'sender_kinds': kinds} if item['code'] == 'unifonic' else item for item in original(model)
                ))
                with self.assertRaises(ValidationError):
                    self.env['liwan.integration.registry']._liwan_provider_map()

    def test_probe_reads_the_message_log_with_the_app_sid_in_the_body(self):
        with unifonic_http(answer(200, {'success': True, 'message': '', 'errorCode': 'ER-00', 'data': {'messages': []}})) as call:
            self.assertEqual(unifonic.probe(APP_NAME, CREDENTIALS), '')
        self.assertEqual(call.call_args.args, (PROBE_URL,))
        self.assertEqual(call.call_args.kwargs['data'], {'AppSid': APP_SID, 'Limit': 1})
        self.assertNotIn('params', call.call_args.kwargs)

    def test_a_refused_app_sid_fails_the_probe_without_naming_it(self):
        with unifonic_http(refused(401, 'Authentication failed', 'ER-1')):
            with self.assertRaises(errors.ProviderError) as raised:
                unifonic.probe(APP_NAME, CREDENTIALS)
        self.assertEqual(str(raised.exception), 'Authentication failed (ER-1)')
        self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), (False, False))
        self.assertNotIn(APP_SID, str(raised.exception))

    def test_send_posts_the_sender_name_and_the_recipient_without_plus(self):
        with unifonic_http(accepted(units=2)) as call:
            sent = unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
        self.assertEqual(call.call_args.args, (SEND_URL,))
        self.assertEqual(call.call_args.kwargs['data'], {
            'AppSid': APP_SID, 'SenderID': SENDER_NAME, 'Recipient': '966501234567', 'Body': 'hello', 'responseType': 'JSON',
        })
        self.assertEqual(sent, {
            'provider_message_id': '42000348806924', 'segments': 2, 'accepted': True, 'error_code': None, 'error_message': None,
        })

    def test_success_spelled_as_text_is_a_success(self):
        with unifonic_http(accepted(status='Queued', success='true')):
            self.assertTrue(unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)['accepted'])

    def test_a_rejected_status_is_not_accepted(self):
        with unifonic_http(accepted(status='Rejected')):
            sent = unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
        self.assertEqual((sent['accepted'], sent['error_message']), (False, 'Unifonic answered Rejected.'))

    def test_a_refusal_is_final_a_429_retries_and_a_5xx_is_unconfirmed(self):
        cases = (
            (refused(480, 'This user cannot use specified SenderID', 'ER-80'), (False, False)),
            (answer(200, {'success': False, 'message': 'Dest num is too short', 'errorCode': 'ER-04', 'data': {}}), (False, False)),
            (refused(429, 'Too many requests', 'ER-29'), (True, False)),
            (refused(599, 'Request failed', 'ER-99'), (False, True)),
        )
        for response, expected in cases:
            with self.subTest(status=response.status_code), unifonic_http(response):
                with self.assertRaises(errors.ProviderError) as raised:
                    unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
                self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), expected)

    def test_an_unreachable_provider_retries_only_when_nothing_was_sent(self):
        for failure, expected in ((requests.ConnectTimeout('slow'), (True, False)), (requests.ReadTimeout('late'), (False, True))):
            with self.subTest(failure=failure), unifonic_http(failure):
                with self.assertRaises(errors.ProviderError) as raised:
                    unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
                self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), expected)

    def test_an_answer_without_a_message_id_is_unconfirmed(self):
        with unifonic_http(answer(200, {'success': True, 'message': '', 'errorCode': 'ER-00', 'data': {'Status': 'Sent'}})):
            with self.assertRaises(errors.ProviderError) as raised:
                unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
        self.assertTrue(raised.exception.unconfirmed)

    def test_a_2xx_that_does_not_say_success_is_unconfirmed_and_never_retried(self):
        with_id = {'data': {'MessageID': 42000348806924, 'Status': 'Sent'}}
        ambiguous = (
            answer(200, {'message': '', 'data': {'Status': 'Sent'}}),
            answer(200, {'success': 'maybe', 'data': {}}),
            answer(200, with_id),
            answer(200, ['not', 'an', 'object']),
        )
        for response in ambiguous:
            with self.subTest(payload=response.json.return_value), unifonic_http(response):
                with self.assertRaises(errors.ProviderError) as raised:
                    unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
                self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), (False, True))

    def test_a_2xx_with_a_body_that_is_not_json_is_unconfirmed(self):
        response = MagicMock(status_code=200)
        response.json.side_effect = ValueError('not json')
        with unifonic_http(response):
            with self.assertRaises(errors.ProviderError) as raised:
                unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
        self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), (False, True))

    def test_success_spelled_as_text_false_is_a_final_refusal(self):
        response = answer(200, {'success': 'False', 'message': 'Dest num is too short', 'errorCode': 'ER-04', 'data': {}})
        with unifonic_http(response):
            with self.assertRaises(errors.ProviderError) as raised:
                unifonic.send_message(APP_NAME, CREDENTIALS, MESSAGE)
        self.assertEqual(str(raised.exception), 'Dest num is too short (ER-04)')
        self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), (False, False))

    def test_a_probe_answered_without_an_explicit_success_is_not_a_valid_connection(self):
        for response in (answer(200, {'data': {'messages': []}}), answer(200, {'success': 'maybe'})):
            with self.subTest(payload=response.json.return_value), unifonic_http(response):
                with self.assertRaises(errors.ProviderError) as raised:
                    unifonic.probe(APP_NAME, CREDENTIALS)
                self.assertEqual((raised.exception.retryable, raised.exception.unconfirmed), (False, True))
                self.assertNotIn(APP_SID, str(raised.exception))

    def test_anything_but_sms_text_from_a_sender_name_is_refused_before_a_call(self):
        variants = ({'channel': 'whatsapp'}, {'sender_kind': 'number'}, {'body': False, 'content_sid': 'HX' + 'b' * 32})
        for change in variants:
            with self.subTest(change=change), unifonic_http() as call:
                with self.assertRaises(errors.ProviderError):
                    unifonic.send_message(APP_NAME, CREDENTIALS, {**MESSAGE, **change})
                call.assert_not_called()


@tagged('post_install', '-at_install', 'liwan')
class TestUnifonicConnection(LiwanIntegrationsCase):

    def setUp(self):
        super().setUp()
        self.commits = MagicMock(return_value=float('inf'))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_commit_progress', self.commits))
        self.Message = self.env['liwan.integration.message']
        self.login(self.admin)

    def connect(self):
        ok = answer(200, {'success': True, 'message': '', 'errorCode': 'ER-00', 'data': {'messages': []}})
        with unifonic_http(ok):
            result = self.api('POST', f'{BASE}/connections', {
                'provider': 'unifonic', 'external_id': APP_NAME, 'secrets': {'app_sid': APP_SID},
            })
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def add_sender(self, connection_id, **body):
        return self.api('POST', f'{BASE}/senders', {
            'connection_id': connection_id, 'channel': 'sms', 'kind': 'alphanumeric', 'value': SENDER_NAME, 'is_default': True,
            **body,
        })

    def test_the_provider_is_offered_with_its_sender_kinds(self):
        by_code = {item['code']: item for item in self.api('GET', f'{BASE}/providers').json()['items']}
        self.assertEqual(by_code['unifonic']['secrets'], ['app_sid'])
        self.assertEqual(by_code['unifonic']['capabilities'], ['messaging.send'])
        self.assertEqual(by_code['unifonic']['sender_kinds'], {'sms': ['alphanumeric']})
        self.assertIn('messaging.templates', by_code['twilio']['capabilities'])
        self.assertEqual(by_code['twilio']['sender_kinds'], {
            'sms': ['alphanumeric', 'number', 'service'], 'whatsapp': ['number', 'service'], 'voice': ['number'],
        })
        self.assertEqual(by_code['meta']['capabilities'], [])
        self.assertEqual(by_code['meta']['sender_kinds'], {})

    def test_an_ambiguous_probe_answer_connects_nothing(self):
        with unifonic_http(answer(200, {'message': '', 'data': {'messages': []}})):
            result = self.api('POST', f'{BASE}/connections', {
                'provider': 'unifonic', 'external_id': APP_NAME, 'secrets': {'app_sid': APP_SID},
            })
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(result.json()['code'], 'integration_rejected')
        self.assertNotIn(APP_SID, result.text)
        self.assertFalse(self.env['liwan.integration.connection'].search([('provider', '=', 'unifonic')]))

    def test_a_provider_without_templates_has_no_template_list(self):
        connection_id = self.connect()['id']
        result = self.api('GET', f'{BASE}/messaging/templates?connection_id={connection_id}')
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual((result.json()['code'], result.json()['field']), ('invalid', 'connection_id'))

    def test_connecting_stores_the_app_sid_and_never_returns_it(self):
        body = self.connect()
        self.assertEqual((body['provider'], body['state'], body['external_id']), ('unifonic', 'connected', APP_NAME))
        self.assertEqual(body['secrets'], [{'name': 'app_sid', 'present': True}])
        self.assertEqual(body['webhooks'], [])
        self.assertNotIn(APP_SID, str(body))

    def test_a_refused_app_sid_connects_nothing(self):
        with unifonic_http(refused(401, 'Authentication failed', 'ER-1')):
            result = self.api('POST', f'{BASE}/connections', {
                'provider': 'unifonic', 'external_id': APP_NAME, 'secrets': {'app_sid': APP_SID},
            })
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(result.json()['code'], 'integration_rejected')
        self.assertFalse(self.env['liwan.integration.connection'].search([('provider', '=', 'unifonic')]))

    def test_only_a_sender_name_for_sms_is_accepted(self):
        connection_id = self.connect()['id']
        for body, field in (({'kind': 'number', 'value': '+966501234567'}, 'kind'), ({'channel': 'whatsapp', 'kind': 'number', 'value': '+966501234567'}, 'channel'), ({'channel': 'voice', 'kind': 'number', 'value': '+966501234567'}, 'channel')):
            with self.subTest(body=body):
                result = self.add_sender(connection_id, **body)
                self.assertEqual(result.status_code, 422, result.text)
                self.assertEqual(result.json()['field'], field)
        created = self.add_sender(connection_id)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual((created.json()['provider'], created.json()['kind']), ('unifonic', 'alphanumeric'))

    def test_the_model_refuses_a_kind_the_provider_does_not_send_from(self):
        connection = self.env['liwan.integration.connection'].browse(self.connect()['id'])
        with self.assertRaises(ValidationError):
            self.env['liwan.integration.sender'].create({
                'connection_id': connection.id, 'channel': 'whatsapp', 'kind': 'number', 'value': '+966501234567',
            })

    def test_a_message_is_sent_through_the_outbox_and_promises_no_receipt(self):
        connection_id = self.connect()['id']
        self.assertEqual(self.add_sender(connection_id).status_code, 201)
        state = self.env['liwan.integration.messaging']._liwan_send(to=RECIPIENT, origin='test', body='مرحبا')
        self.assertEqual((state['state'], state['has_receipt']), ('queued', False))
        row = self.Message.browse(state['id'])
        self.assertEqual((row.provider, row.account_ref, row.sender_value), ('unifonic', APP_NAME, SENDER_NAME))
        with unifonic_http(accepted()) as call:
            self.Message._liwan_run_outbox()
        self.Message.invalidate_model()
        self.assertEqual((row.state, row.provider_message_id, row.segments), ('sent', '42000348806924', 1))
        self.assertEqual(call.call_args.kwargs['data']['Recipient'], '966501234567')
        self.assertNotIn('statusCallback', call.call_args.kwargs['data'])

    def test_a_template_is_refused_at_queue_time_because_unifonic_sends_no_templates(self):
        self.assertEqual(self.add_sender(self.connect()['id']).status_code, 201)
        with self.assertRaises(LiwanAccessRule) as refused:
            self.env['liwan.integration.messaging']._liwan_send(to=RECIPIENT, origin='test', body=None, content_sid=TEMPLATE)
        self.assertEqual((refused.exception.code, refused.exception.field), ('invalid', 'content_sid'))
        self.assertFalse(self.Message.search([('provider', '=', 'unifonic')]))
