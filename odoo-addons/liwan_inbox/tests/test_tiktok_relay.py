# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shared relay binding of a TikTok account (D13): connect binds, delete queues the unbinding, the cron retries."""
import os
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.tests import tagged

from . import tiktok_payloads as tt
from .common import LiwanInboxCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.models import channel_tiktok, tiktok_unbind
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE, MAX_ATTEMPTS

RELAY_URL = 'http://tiktok-relay:8090'
PROXY_TOKEN = 'test-only-relay-proxy-token-0123456789'
REDIRECT_URI = 'https://liwan.test/api/v1/integrations/oauth/tiktok/callback'


class Answer:
    """The relay's answer as `requests` exposes it: a status and its `ok` property."""

    def __init__(self, status_code=200):
        self.status_code = status_code

    @property
    def ok(self):
        return self.status_code < 400


@tagged('post_install', '-at_install', 'liwan')
class TestTikTokRelay(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, {
            'LIWAN_TIKTOK_CLIENT_KEY': tt.CLIENT_KEY,
            'LIWAN_TIKTOK_CLIENT_SECRET': tt.CLIENT_SECRET,
            'LIWAN_TIKTOK_REDIRECT_URI': REDIRECT_URI,
        })
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key=INBOX_FEATURE, enabled=True)

    def relay(self, url=RELAY_URL, token=PROXY_TOKEN):
        """The operator's relay configuration for one deployment, restored at the end of the test."""
        return patch.dict(os.environ, {'LIWAN_TIKTOK_RELAY_URL': url, 'LIWAN_TIKTOK_RELAY_TOKEN': token})

    def make_tiktok(self, business_id=tt.BUSINESS_ID, bound=False, state='connected'):
        return self.make_tiktok_channel(business_id, state=state, tiktok_bound=bound)

    def channels(self):
        return self.env['liwan.inbox.channel'].search([('kind', '=', 'tiktok')])

    def create_channel(self):
        """Create a TikTok channel on a connected account through the API; returns the HTTP answer."""
        self.login(self.manager)
        connection = self.make_tiktok_connection(tt.BUSINESS_ID)
        return self.api('POST', '/api/v1/inbox/channels', {'name': 'TikTok shop', 'kind': 'tiktok', 'connection_id': connection.id})

    def test_creating_the_channel_binds_the_account_with_the_tenant_database(self):
        with self.relay(), patch.object(channel_tiktok.requests, 'request', return_value=Answer()) as request:
            response = self.create_channel()
        self.assertEqual(response.status_code, 200, response.text)
        channel = self.channels()
        self.assertEqual(len(channel), 1)
        self.assertTrue(channel.tiktok_bound)
        self.assertEqual(request.call_count, 1)
        args, kwargs = request.call_args
        self.assertEqual(args, ('PUT', f'{RELAY_URL}/internal/tiktok/bindings/{tt.BUSINESS_ID}'))
        self.assertEqual(kwargs['headers'], {'X-Liwan-Proxy-Token': PROXY_TOKEN})
        self.assertEqual(kwargs['json'], {'tenant_id': self.env.cr.dbname})
        self.assertNotIn(PROXY_TOKEN, str(kwargs['json']))

    def test_creating_the_channel_makes_no_relay_call_without_its_url(self):
        with self.relay(url=''), patch.object(channel_tiktok.requests, 'request') as request:
            response = self.create_channel()
        self.assertEqual(response.status_code, 200, response.text)
        request.assert_not_called()
        self.assertFalse(self.channels().tiktok_bound)

    def test_a_relay_without_its_token_stays_unused(self):
        channel = self.make_tiktok()
        with self.relay(token=''), patch.object(channel_tiktok.requests, 'request') as request:
            self.assertFalse(channel._liwan_tiktok_bind())
        request.assert_not_called()
        self.assertFalse(channel.tiktok_bound)

    def unbinds(self):
        return self.env['liwan.inbox.tiktok.unbind'].search([])

    def delete_bound_channel(self):
        """Delete a bound channel with the relay configured; the deletion itself must not call it."""
        channel = self.make_tiktok(bound=True)
        with self.relay(), patch.object(channel_tiktok.requests, 'request') as request:
            channel.unlink()
        request.assert_not_called()
        self.assertFalse(self.channels())
        return self.unbinds()

    def run_cron(self, answer=None, side_effect=None):
        with self.relay(), patch.object(
            channel_tiktok.requests, 'request', return_value=answer, side_effect=side_effect,
        ) as request:
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        return request

    def test_deleting_a_channel_queues_the_unbinding_and_the_cron_removes_it(self):
        self.assertEqual(self.delete_bound_channel().mapped('open_id'), [tt.BUSINESS_ID])
        request = self.run_cron(Answer())
        args, kwargs = request.call_args
        self.assertEqual(args, ('DELETE', f'{RELAY_URL}/internal/tiktok/bindings/{tt.BUSINESS_ID}'))
        # The relay token proves no tenant, so the unbind names this one, as the bind does.
        self.assertEqual(kwargs['json'], {'tenant_id': self.env.cr.dbname})
        self.assertNotIn(PROXY_TOKEN, str(kwargs['json']))
        self.assertFalse(self.unbinds())

    def test_a_failed_unbinding_stays_with_its_reason_and_is_retried(self):
        row = self.delete_bound_channel()
        self.run_cron(Answer(503))
        self.assertEqual((self.reload(row).attempts, row.error), (1, 'HTTP 503'))
        self.run_cron(side_effect=requests.ConnectionError('down'))
        self.assertEqual((self.reload(row).attempts, row.error), (2, 'unreachable'))
        self.run_cron(Answer())
        self.assertFalse(self.unbinds())

    def test_a_binding_held_by_another_tenant_leaves_nothing_to_remove(self):
        self.delete_bound_channel()
        self.run_cron(Answer(409))
        self.assertFalse(self.unbinds())

    def test_reconnecting_the_account_drops_its_queued_unbinding(self):
        """Through the API, so the channel manager's own rights queue the row and drop it."""
        channel = self.make_tiktok(bound=True)
        connection = channel.connection_id
        self.login(self.manager)
        with self.relay(), patch.object(channel_tiktok.requests, 'request', return_value=Answer()) as request:
            deleted = self.api('DELETE', f'/api/v1/inbox/channels/{channel.id}')
            self.assertEqual(deleted.status_code, 204, deleted.text)
            request.assert_not_called()
            self.assertEqual(len(self.unbinds()), 1)
            created = self.api('POST', '/api/v1/inbox/channels', {
                'name': 'TikTok shop', 'kind': 'tiktok', 'connection_id': connection.id,
            })
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual([call.args[0] for call in request.call_args_list], ['PUT'])
        self.assertFalse(self.unbinds())

    def test_an_exhausted_unbinding_is_reported_once_and_retried_daily(self):
        row = self.delete_bound_channel()
        for _attempt in range(MAX_ATTEMPTS - 1):
            self.run_cron(Answer(503))
        with self.assertLogs(tiktok_unbind._logger, 'ERROR'):
            self.run_cron(Answer(503))
        self.assertEqual(self.reload(row).attempts, MAX_ATTEMPTS)
        self.run_cron(Answer()).assert_not_called()
        self.assertTrue(row.exists())
        tomorrow = fields.Datetime.now() + timedelta(days=1, minutes=1)
        with patch.object(fields.Datetime, 'now', return_value=tomorrow):
            self.run_cron(Answer())
        self.assertFalse(self.unbinds())

    def test_a_queued_unbinding_of_a_live_account_is_dropped_without_a_call(self):
        """The new channel's request did not see the row, so it is still queued when the cron runs."""
        self.env['liwan.inbox.tiktok.unbind'].create({'open_id': tt.BUSINESS_ID})
        channel = self.make_tiktok(bound=True)
        self.run_cron(Answer()).assert_not_called()
        self.assertFalse(self.unbinds())
        self.assertTrue(self.reload(channel).tiktok_bound)

    def test_a_channel_that_appears_during_the_removal_is_bound_again(self):
        connection = self.make_tiktok_connection(tt.BUSINESS_ID)
        self.env['liwan.inbox.tiktok.unbind'].create({'open_id': tt.BUSINESS_ID})
        methods = []

        def answer(method, *_args, **_kwargs):
            methods.append(method)
            if method == 'DELETE':
                self.env['liwan.inbox.channel'].create({
                    'name': 'TikTok shop', 'kind': 'tiktok', 'state': 'connected', 'connection_id': connection.id,
                    'tiktok_bound': True,
                })
            return Answer()

        self.run_cron(side_effect=answer)
        self.assertEqual(methods, ['DELETE', 'PUT'])
        self.assertTrue(self.channels().tiktok_bound)

    def test_the_binding_retries_stop_at_the_cron_deadline(self):
        self.make_tiktok()
        self.commits.return_value = 0
        self.run_cron(Answer()).assert_not_called()

    def test_deleting_a_channel_without_a_relay_queues_nothing(self):
        channel = self.make_tiktok()
        with self.relay(url=''):
            channel.unlink()
        self.assertFalse(self.unbinds())

    def test_a_bound_channel_is_not_registered_again(self):
        self.make_tiktok(bound=True)
        with self.relay(), patch.object(channel_tiktok.requests, 'request') as request:
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        request.assert_not_called()

    def test_the_cron_retries_a_channel_the_relay_refused(self):
        channel = self.make_tiktok()
        with self.relay(), patch.object(channel_tiktok.requests, 'request', return_value=Answer(503)) as request:
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        self.assertEqual(request.call_count, 1)
        self.assertFalse(self.reload(channel).tiktok_bound)
        with self.relay(), patch.object(channel_tiktok.requests, 'request', return_value=Answer()) as request:
            self.env['liwan.inbox.channel']._liwan_retry_tiktok_bindings()
        self.assertEqual(request.call_count, 1)
        self.assertTrue(self.reload(channel).tiktok_bound)

    def test_a_binding_conflict_leaves_the_channel_unbound(self):
        channel = self.make_tiktok()
        with self.relay(), patch.object(channel_tiktok.requests, 'request', return_value=Answer(409)):
            self.assertFalse(channel._liwan_tiktok_bind())
        self.assertFalse(channel.tiktok_bound)

    def test_an_unreachable_relay_leaves_the_channel_unbound(self):
        channel = self.make_tiktok()
        with self.relay(), patch.object(
            channel_tiktok.requests, 'request', side_effect=requests.ConnectionError('down'),
        ):
            self.assertFalse(channel._liwan_tiktok_bind())
        self.assertFalse(channel.tiktok_bound)

    def test_a_refused_deletion_keeps_the_relay_binding(self):
        """A channel with conversations cannot be deleted, so its binding must not be removed."""
        channel = self.make_tiktok(bound=True)
        self.make_conversation(channel=channel)
        with self.relay(), patch.object(channel_tiktok.requests, 'request') as request:
            with self.assertRaises(LiwanAccessRule):
                channel.unlink()
        request.assert_not_called()
        self.assertFalse(self.unbinds())
        self.assertTrue(self.reload(channel).tiktok_bound)
