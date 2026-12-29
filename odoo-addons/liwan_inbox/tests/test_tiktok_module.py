# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A channel kind whose module is off: its routes, webhook and crons stop, and what it stored stays."""
import json
import os
import time
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.tests import tagged

from . import tiktok_payloads as tt
from .campaign_common import CampaignCase
from .common import PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.adapters import tiktok
from odoo.addons.liwan_inbox.models import channel_tiktok
from odoo.addons.liwan_inbox.models.constants import (
    CAMPAIGNS_FEATURE,
    TIKTOK_FEATURE,
    WHATSAPP_FEATURE,
)

HOOK = '/api/v1/inbox/hooks/tiktok'
RELAY = {'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_TIKTOK_RELAY_TOKEN': 'test-only-relay-token'}
APP = {
    'LIWAN_TIKTOK_CLIENT_KEY': tt.CLIENT_KEY,
    'LIWAN_TIKTOK_CLIENT_SECRET': tt.CLIENT_SECRET,
    'LIWAN_TIKTOK_REDIRECT_URI': 'https://liwan.test/api/v1/inbox/tiktok/callback',
}


@tagged('post_install', '-at_install', 'liwan')
class TestTikTokModuleGate(CampaignCase):

    def off(self, key, retained=False):
        set_probe_feature(self, key=key, enabled=False, retained=retained)

    def test_tiktok_off_closes_its_doors_and_keeps_history(self):
        tiktok_channel = self.make_tiktok_channel()
        conversation = self.make_conversation(channel=tiktok_channel)
        self.off(TIKTOK_FEATURE)
        self.authenticate(self.manager.login, PASSWORD)
        base = f'/api/v1/inbox/channels/{tiktok_channel.id}'
        for method, path in (
            ('GET', f'{base}/tiktok/shortcuts'), ('POST', f'{base}/tiktok/shortcuts'),
            ('PATCH', f'{base}/tiktok/shortcuts/1'), ('DELETE', f'{base}/tiktok/shortcuts/1'),
            ('POST', f'{base}/tiktok/shortcuts/enable'),
            ('GET', f'{base}/tiktok/sync'), ('POST', f'{base}/tiktok/sync'),
        ):
            response = self.api(method, path, json=None if method == 'GET' else {})
            self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'), path)
        self.assertEqual(self.api('GET', base).status_code, 200)
        self.assertEqual(self.api('GET', f'/api/v1/inbox/conversations/{conversation.id}').status_code, 200)

    def test_a_new_tiktok_channel_needs_the_key(self):
        connection = self.make_tiktok_connection()
        self.off(TIKTOK_FEATURE)
        self.login(self.manager)
        response = self.api('POST', '/api/v1/inbox/channels', {
            'name': 'TikTok shop', 'kind': 'tiktok', 'connection_id': connection.id,
        })
        self.assertError(response, 403, 'feature_not_included')
        self.assertFalse(self.env['liwan.inbox.channel'].search([('kind', '=', 'tiktok')]))

    def test_the_tiktok_webhook_refuses(self):
        self.make_tiktok_channel(business_id=tt.BUSINESS_ID)
        self.off(TIKTOK_FEATURE)
        before = self.env['liwan.inbox.event'].search_count([])
        raw = json.dumps(tt.receive_text()).encode()
        with patch.dict(os.environ, APP):
            response = self.url_open(HOOK, data=raw, headers={
                'Content-Type': 'application/json',
                'Tiktok-Signature': tt.signed(raw, tt.CLIENT_SECRET, int(time.time())),
            }, method='POST')
        self.assertError(response, 403, 'feature_not_included')
        self.assertEqual(self.env['liwan.inbox.event'].search_count([]), before)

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

    def test_the_welcome_is_not_pushed(self):
        channel = self.make_tiktok_channel()
        channel.write({'welcome_enabled': True, 'tiktok_welcome_id': 'am-welcome'})
        self.off(TIKTOK_FEATURE)
        with patch.object(tiktok, 'set_auto_message_status') as status:
            channel.write({'welcome_enabled': False})
        status.assert_not_called()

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
        # The state of a real switch-off: the key stays readable, so only the crons' own check stops a Meta call.
        self.off(WHATSAPP_FEATURE, retained=True)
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
