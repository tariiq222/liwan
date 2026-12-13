# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company callback policy: disabled by default, validated consent audio and withdrawal."""
import json
from datetime import timedelta, timezone
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import set_feature, wav_content
from .test_telephony_queue_api import LiwanTelephonyQueueApiCase
from odoo.addons.liwan_api.controllers.common import ApiError


@tagged('post_install', '-at_install', 'liwan')
class TestQueueCallback(LiwanTelephonyQueueApiCase):

    def prompt(self):
        return self.env['liwan.telephony.prompt']._liwan_upload('Callback consent', 'consent.wav', wav_content())

    def enable(self):
        set_feature(self, 'telephony.ivr')
        prompt = self.prompt()
        self.line.is_default_outbound = True
        self.queue.write({'callback_enabled': True, 'callback_prompt_id': prompt.id})
        return prompt

    def test_disabled_defaults_are_public_but_audio_is_only_in_signed_payload(self):
        path = f'/api/v1/telephony/queues/{self.queue.id}'
        value = self.ok('GET', path)
        self.assertEqual((value['callbackEnabled'], value['callbackDelaySeconds'], value['callbackPromptId']), (False, 30, None))
        prompt = self.enable()
        value = self.ok('PATCH', path, {'callbackEnabled': True, 'callbackDelaySeconds': 45, 'callbackPromptId': prompt.id})
        self.assertEqual((value['callbackEnabled'], value['callbackDelaySeconds'], value['callbackPromptId']), (True, 45, prompt.id))
        self.assertNotIn('contentBase64', value)
        payload = self.queue._liwan_agent_payload()
        self.assertTrue(payload['callback_enabled'])
        self.assertEqual(payload['callback_delay_seconds'], 45)
        self.assertEqual(payload['callback_prompt'], {'id': prompt.id, 'content_base64': prompt.content.decode('ascii')})

    def test_invalid_callback_writes_are_rejected_atomically(self):
        set_feature(self, 'telephony.ivr')
        prompt = self.prompt()
        branch, _extension, _queue = self.make_branch()
        other = self.env['liwan.telephony.prompt'].with_company(branch)._liwan_upload('Other', 'other.wav', wav_content())
        path = f'/api/v1/telephony/queues/{self.queue.id}'
        for payload, field in (
            ({'callbackEnabled': 'true'}, 'callbackEnabled'),
            ({'callbackDelaySeconds': True}, 'callbackDelaySeconds'),
            ({'callbackDelaySeconds': 14}, 'callbackDelaySeconds'),
            ({'callbackDelaySeconds': 301}, 'callbackDelaySeconds'),
            ({'callbackPromptId': False}, 'callbackPromptId'),
            ({'callbackPromptId': other.id}, 'callbackPromptId'),
            ({'callbackPromptId': 999999999}, 'callbackPromptId'),
            ({'callbackEnabled': True}, 'callbackPromptId'),
            ({'callbackEnabled': True, 'callbackPromptId': prompt.id, 'callbackDelaySeconds': 300}, 'callbackDelaySeconds'),
        ):
            with self.subTest(payload=payload):
                response = self.api('PATCH', path, json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()['field'], field)
        self.assertFalse(self.queue.callback_enabled)
        self.assertFalse(self.queue.callback_prompt_id)

    def test_enabling_requires_ivr_but_disabling_survives_withdrawal(self):
        prompt = self.enable()
        set_feature(self, 'telephony.ivr', False)
        self.assertFalse(self.queue._liwan_agent_payload()['callback_enabled'])
        self.assertIsNone(self.queue._liwan_agent_payload()['callback_prompt'])
        response = self.api('PATCH', f'/api/v1/telephony/queues/{self.queue.id}', json={'callbackEnabled': True})
        self.assertEqual(response.status_code, 403, response.text)
        self.ok('PATCH', f'/api/v1/telephony/queues/{self.queue.id}', {'callbackEnabled': False})
        self.assertEqual(self.queue.callback_prompt_id, prompt)

    def test_callback_only_prompt_cannot_be_deleted_even_if_queue_archived(self):
        prompt = self.enable()
        self.queue.active = False
        with self.assertRaises(ApiError):
            prompt.unlink()
        self.queue.write({'callback_enabled': False, 'callback_prompt_id': False})
        prompt.unlink()
        self.assertFalse(prompt.exists())

    def test_resync_withdraws_callback_when_queues_feature_is_removed(self):
        self.enable()
        sent = self.record_calls('liwan.telephony.queue', '_liwan_queue_agent_push')
        self.set_agent()
        set_feature(self, 'telephony.queues', False)
        self.env['liwan.telephony.cron']._liwan_resync_queues()
        self.assertIn(self.queue.id, sent)
        self.assertFalse(self.queue._liwan_agent_payload()['callback_enabled'])

    def test_withdrawal_retries_durably_then_reenable_gets_a_new_revision(self):
        self.enable()
        self.set_agent()
        sent = []
        fail = [True]

        def transport(method, url, payload, headers):
            value = json.loads(payload)
            if '/queues/' in url:
                sent.append(value)
                if fail[0]:
                    raise ApiError(503, 'unavailable', 'Synthetic cell outage')
            return {'ok': True}

        self.patch_agent(transport)
        self.env['liwan.telephony.queue']._liwan_sync_callbacks()
        self.assertTrue(self.queue.callback_sync_pending)
        enabled_revision = int(self.queue.callback_revision)
        set_feature(self, 'telephony.ivr', False)
        self.assertTrue(self.queue.callback_sync_pending)
        self.assertGreater(int(self.queue.callback_revision), enabled_revision)
        fail[0] = False
        self.env['liwan.telephony.queue']._liwan_sync_callbacks()
        self.assertFalse(self.queue.callback_sync_pending)
        self.assertFalse(sent[-1]['callback_enabled'])
        withdrawn_revision = sent[-1]['callback_revision']
        set_feature(self, 'telephony.ivr', True)
        self.env['liwan.telephony.queue']._liwan_sync_callbacks()
        self.assertGreater(sent[-1]['callback_revision'], withdrawn_revision)
        self.assertTrue(sent[-1]['callback_enabled'])

    def test_default_outbound_line_withdrawal_prevents_callback(self):
        self.enable()
        self.assertTrue(self.queue._liwan_agent_payload()['callback_enabled'])
        self.line.is_default_outbound = False
        self.assertTrue(self.queue.callback_sync_pending)
        self.assertFalse(self.queue._liwan_agent_payload()['callback_enabled'])
        response = self.api('PATCH', f'/api/v1/telephony/queues/{self.queue.id}', json={'callbackEnabled': True})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['field'], 'callbackEnabled')

    def test_every_queue_push_fences_changes_to_member_availability(self):
        self.set_agent()
        first = int(self.queue.callback_revision)
        self.queue._liwan_queue_agent_push()
        self.assertGreater(int(self.queue.callback_revision), first)

    def test_expired_callback_lease_is_closed_then_renewed_with_a_new_generation(self):
        self.enable()
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append(json.loads(payload)) or {'ok': True})
        before = int(self.queue.callback_revision)
        deadline = self.queue.callback_expires_at
        self.assertGreater(deadline, fields.Datetime.now())
        self.assertLessEqual(deadline, fields.Datetime.now() + timedelta(minutes=5))
        with patch('odoo.fields.Datetime.now', return_value=deadline + timedelta(seconds=1)):
            payload = self.queue._liwan_agent_payload()
            self.assertFalse(payload['callback_enabled'])
            self.assertEqual(payload['callback_expires_at'], 0)
            self.env['liwan.telephony.queue']._liwan_sync_callbacks()
            self.assertTrue(sent[-1]['callback_enabled'])
            self.assertGreater(sent[-1]['callback_revision'], before)
            self.assertGreater(sent[-1]['callback_expires_at'], int(deadline.replace(tzinfo=timezone.utc).timestamp()))
