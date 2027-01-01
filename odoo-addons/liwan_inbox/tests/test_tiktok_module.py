# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A channel kind whose module is off: its routes and crons stop, and what it stored stays (messages: test_channel_module_off)."""
import os
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.tests import tagged

from .campaign_common import CampaignCase
from .common import PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.adapters import errors, tiktok
from odoo.addons.liwan_inbox.models import channel_tiktok
from odoo.addons.liwan_inbox.models.constants import (
    CAMPAIGNS_FEATURE,
    TIKTOK_FEATURE,
    WHATSAPP_FEATURE,
)
from odoo.addons.liwan_inbox.models.tiktok_shortcut import (
    AUTO_TYPES,
    ENABLED_FIELDS,
    LIMITS,
)

RELAY = {'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_TIKTOK_RELAY_TOKEN': 'test-only-relay-token'}


@tagged('post_install', '-at_install', 'liwan')
class TestTikTokModuleGate(CampaignCase):

    def off(self, key, retained=True):
        """Switch KEY off as an operator does: it stays in the retained-read list."""
        set_probe_feature(self, key=key, enabled=False, retained=retained)

    def test_tiktok_off_closes_its_doors_and_keeps_history(self):
        tiktok_channel = self.make_tiktok_channel()
        conversation = self.make_conversation(channel=tiktok_channel)
        self.off(TIKTOK_FEATURE)
        self.authenticate(self.manager.login, PASSWORD)
        base = f'/api/v1/inbox/channels/{tiktok_channel.id}'
        reads = [f'{base}/tiktok/shortcuts', f'{base}/tiktok/sync']
        for method, path in (
            ('POST', f'{base}/tiktok/shortcuts'), ('PATCH', f'{base}/tiktok/shortcuts/1'), ('DELETE', f'{base}/tiktok/shortcuts/1'),
            ('POST', f'{base}/tiktok/sync'),
        ):
            self.assertError(self.api(method, path, {}), 403, 'feature_not_included')
        for kind in LIMITS:
            self.assertError(
                self.api('POST', f'{base}/tiktok/shortcuts/enable', {'kind': kind, 'enabled': True}), 403, 'feature_not_included',
            )
        for path in reads:
            self.assertEqual(self.get(path).status_code, 200, path)  # a key kept for reading still shows the stored settings
        self.off(TIKTOK_FEATURE, retained=False)
        for path in reads:
            self.assertError(self.get(path), 403, 'feature_not_included')
        self.assertEqual(self.api('GET', base).status_code, 200)
        self.assertEqual(self.api('GET', f'/api/v1/inbox/conversations/{conversation.id}').status_code, 200)

    def test_the_questions_and_prompts_are_switched_off_with_the_module_off(self):
        channel = self.make_tiktok_channel(tiktok_questions_enabled=True, tiktok_prompts_enabled=True)
        self.login(self.manager)
        for retained, kind in ((True, 'question'), (False, 'prompt')):
            self.off(TIKTOK_FEATURE, retained=retained)
            with self.subTest(kind=kind, retained=retained), patch.object(tiktok, 'set_auto_message_status') as status:
                response = self.api('POST', f'/api/v1/inbox/channels/{channel.id}/tiktok/shortcuts/enable', {'kind': kind, 'enabled': False})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([call.args[1:] for call in status.call_args_list], [(AUTO_TYPES[kind], False)])
                self.assertFalse(self.reload(channel)[ENABLED_FIELDS[kind]])

    def live_channel(self, business_id='business-open-id-1'):
        """A channel whose welcome and one question TikTok holds, and whose prompts are switched on there."""
        channel = self.make_tiktok_channel(
            business_id, tiktok_prompts_enabled=True, tiktok_welcome_id='am-welcome', welcome_enabled=True,
        )
        self.env['liwan.inbox.tiktok.shortcut'].create({
            'channel_id': channel.id, 'kind': 'question', 'question': 'Open?', 'answer': 'Yes', 'provider_id': 'am-question',
        })
        return channel

    def test_deleting_a_channel_switches_its_own_messages_off_at_tiktok(self):
        self.login(self.manager)
        for state in ('on', 'retained', 'off'):
            set_probe_feature(self, key=TIKTOK_FEATURE, enabled=True)
            channel = self.live_channel(f'business-{state}')
            if state != 'on':
                self.off(TIKTOK_FEATURE, retained=state == 'retained')
            with self.subTest(module=state), patch.object(tiktok, 'set_auto_message_status') as status:
                self.assertEqual(self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}').status_code, 204)
                self.assertEqual(
                    [call.args[1:] for call in status.call_args_list],
                    [('WELCOME_MESSAGE', False), ('SUGGESTED_QUESTION', False), ('CHAT_PROMPT', False)],
                )
                self.assertFalse(channel.exists())

    def test_a_channel_that_tiktok_still_answers_for_is_not_deleted(self):
        channel = self.live_channel()
        shortcut = channel.tiktok_shortcut_ids
        self.login(self.manager)
        for failure in (
            errors.ProviderError('auto message refused', retryable=False, code=40001),
            errors.ProviderError('provider unreachable: ConnectTimeout', retryable=True),
        ):
            with self.subTest(failure=str(failure)), patch.object(tiktok, 'set_auto_message_status', side_effect=failure):
                response = self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}')
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['details'], {'reason': 'inbox_tiktok_auto_message_refused'})
                self.env.invalidate_all()
                self.assertEqual((channel.exists(), shortcut.provider_id), (channel, 'am-question'))
                self.assertFalse(self.env['liwan.inbox.tiktok.unbind'].search([]))

    def test_a_channel_of_a_lost_connection_is_deleted(self):
        """Disabled, marked for a reconnect, and found to need one by this very deletion (an expired grant, a missing scope)."""
        self.login(self.manager)
        past = fields.Datetime.now() - timedelta(days=1)
        refusal = errors.ProviderError('access token is invalid', retryable=False, code=40105)
        for state, values, calls in (
            ('disabled', {'state': 'disabled'}, 0),
            ('marked', {'state': 'error'}, 1),
            ('marked-expired', {'state': 'error', 'token_expires_at': past}, 0),
            ('revoked', {'token_expires_at': past, 'refresh_expires_at': past}, 0),
            ('narrowed', {'scopes': 'user.info.basic'}, 0),
        ):
            channel = self.live_channel(f'business-{state}')
            channel.connection_id.write(values)
            with self.subTest(state=state), patch.object(tiktok, 'set_auto_message_status', side_effect=refusal) as status:
                response = self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}')
                self.assertEqual(response.status_code, 204, response.text)
                self.assertEqual(status.call_count, calls)
                self.assertFalse(channel.exists())

    def test_a_welcome_that_is_already_off_is_not_called_for(self):
        channel = self.make_tiktok_channel(tiktok_welcome_id='am-welcome', welcome_enabled=False)
        self.login(self.manager)
        with patch.object(requests, 'request') as request:
            self.assertEqual(self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}').status_code, 204)
        request.assert_not_called()

    def test_tiktok_is_called_before_the_tenant_profile_is_locked(self):
        """The quota claim locks the tenant's one profile row, so no network call may run while it is held."""
        channel, order = self.live_channel(), []
        entitlement = type(self.env['liwan.entitlement.service'])
        claim = entitlement._liwan_claim_channels

        def claimed(service, delta):
            order.append('claim')
            return claim(service, delta)

        with patch.object(tiktok, 'set_auto_message_status', side_effect=lambda *_args: order.append('tiktok')), \
                patch.object(entitlement, '_liwan_claim_channels', claimed):
            channel.unlink()
        self.assertEqual(order, ['tiktok'] * 3 + ['claim'])

    def test_a_refused_or_empty_deletion_calls_nobody(self):
        channel = self.live_channel()
        self.make_conversation(channel=channel)
        self.login(self.manager)
        with patch.object(requests, 'request') as request:
            refused = self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}')
            self.assertEqual(refused.json()['details'], {'reason': 'inbox_channel_has_conversations'})
            empty = self.make_tiktok_channel('business-open-id-2')
            self.assertEqual(self.api('DELETE', f'/api/v1/inbox/channels/{empty.id}').status_code, 204)
        request.assert_not_called()

    def test_a_new_tiktok_channel_needs_the_key(self):
        connection = self.make_tiktok_connection()
        self.off(TIKTOK_FEATURE)
        self.login(self.manager)
        response = self.api('POST', '/api/v1/inbox/channels', {
            'name': 'TikTok shop', 'kind': 'tiktok', 'connection_id': connection.id,
        })
        self.assertError(response, 403, 'feature_not_included')
        self.assertFalse(self.env['liwan.inbox.channel'].search([('kind', '=', 'tiktok')]))

    def test_tiktok_crons_skip(self):
        channel = self.make_tiktok_channel()
        job = channel._liwan_tiktok_queue_sync()
        shortcut = self.env['liwan.inbox.tiktok.shortcut'].create({
            'channel_id': channel.id, 'kind': 'question', 'question': 'Open?', 'answer': 'Yes',
        })
        self.off(TIKTOK_FEATURE)
        with patch.object(requests, 'request') as request, patch.object(tiktok, 'list_conversations') as listing, \
                patch.object(tiktok, 'create_auto_message') as create:
            self.env['liwan.inbox.tiktok.sync']._liwan_run_tiktok_sync()
            self.env['liwan.inbox.tiktok.shortcut']._liwan_run_pushes()
        for call in (request, listing, create):
            call.assert_not_called()
        self.assertEqual((job.state, job.started_at), ('queued', False))
        self.assertEqual((shortcut.audit, shortcut.provider_id, shortcut.sync_error), ('draft', False, False))

    def test_relay_binding_skips_but_removal_still_runs(self):
        channel = self.make_tiktok_channel()
        with patch.dict(os.environ, RELAY):
            self.env['liwan.inbox.tiktok.unbind']._liwan_queue(['removed-open-id'])
        self.off(TIKTOK_FEATURE)
        answer = MagicMock(status_code=200, ok=True)
        with patch.dict(os.environ, RELAY), \
                patch.object(channel_tiktok.requests, 'request', return_value=answer) as request:
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        self.assertEqual([call.args[0] for call in request.call_args_list], ['DELETE'])
        self.assertFalse(channel.tiktok_bound)
        self.assertFalse(self.env['liwan.inbox.tiktok.unbind'].search([]))

    def test_whatsapp_crons_and_due_campaigns_wait(self):
        self.channel.analytics_sync_requested = True
        self.make_contact()
        campaign = self.launched(scheduled_at=fields.Datetime.now() + timedelta(hours=1))
        campaign.scheduled_at = fields.Datetime.now() - timedelta(minutes=1)
        self.off(WHATSAPP_FEATURE)
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_feature_write(CAMPAIGNS_FEATURE))
        channels = self.env['liwan.inbox.channel']
        with patch.object(requests, 'request') as request:
            channels._liwan_run_health()
            channels._liwan_run_analytics()
            channels._liwan_run_analytics_requested()
            self.run_campaigns()
        request.assert_not_called()
        self.assertTrue(self.channel.analytics_sync_requested)
        self.assertEqual((campaign.state, len(campaign.recipient_ids)), ('scheduled', 0))
        set_probe_feature(self, key=WHATSAPP_FEATURE, enabled=True)
        self.run_campaigns()
        self.assertEqual(campaign.state, 'running')
        self.assertEqual(campaign.recipient_ids.mapped('state'), ['queued'])
