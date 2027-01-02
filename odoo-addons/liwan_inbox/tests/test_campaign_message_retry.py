# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A campaign message is sent by its campaign only: the message-level retry refuses it, and its origin outlives the recipient's link."""
import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .campaign_common import BASE, CampaignCase
from .common import PASSWORD

Message = 'liwan.inbox.message'
REASON = 'inbox_campaign_message_retry'
SCRIPT = Path(__file__).parents[1] / 'migrations' / '19.0.1.41.0' / 'post-backfill_message_campaign.py'


def load_migration():
    spec = importlib.util.spec_from_file_location('backfill_message_campaign', SCRIPT)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestCampaignMessageRetry(CampaignCase):

    def dispatched(self):
        """A running campaign whose one recipient was sent the template: (campaign, recipient, message)."""
        contact = self.make_contact()
        campaign = self.launched()
        self.dispatch_all(campaign)
        recipient = self.recipient_of(campaign, contact)
        return campaign, recipient, recipient.message_id

    def failed(self, code=131049):
        campaign, recipient, message = self.dispatched()
        self.fail_status(message, code)
        return campaign, recipient, message

    def thread_message(self, message):
        response = self.api('GET', f'{BASE}/conversations/{message.conversation_id.id}/messages')
        self.assertEqual(response.status_code, 200, response.text)
        return next(item for item in response.json()['items'] if item['id'] == message.id)

    def assert_refused_to_every_role(self, campaign, recipient, message):
        fields_read = ('message_id', 'state', 'failure', 'error_code', 'error', 'sent_at', 'dispatched_at', 'skip_reason')
        before = recipient.read(fields_read)
        messages = self.env[Message].search_count([])
        for user in (self.agent, self.supervisor, self.manager):
            with self.subTest(user=user.login):
                self.authenticate(user.login, PASSWORD)
                response = self.api('POST', f'{BASE}/messages/{message.id}/retry')
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['details']['reason'], REASON)
                self.env.invalidate_all()
                self.assertEqual(message.delivery_state, 'failed')
                self.assertEqual(recipient.read(fields_read), before)
                self.assertFalse(self.env[Message].search_count([('delivery_state', '=', 'queued')]))
                self.assertEqual(self.env[Message].search_count([]), messages)
                self.assertEqual(self.thread_message(message)['campaign'], {'id': campaign.id, 'name': campaign.name})

    def test_a_failed_message_of_a_running_campaign_is_not_retried(self):
        campaign, recipient, message = self.failed()
        self.assertEqual(campaign.state, 'running')
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_failed_message_of_a_paused_campaign_is_not_retried(self):
        campaign, recipient, message = self.failed()
        campaign.action_pause()
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_failed_message_of_a_done_campaign_is_not_retried(self):
        campaign, recipient, message = self.failed()
        self.run_campaigns()
        self.assertEqual(campaign.state, 'done')
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_released_recipient_leaves_the_message_its_campaign_and_the_refusal(self):
        campaign, recipient, message = self.failed(131042)
        self.assertEqual((recipient.state, recipient.message_id.id), ('pending', False))
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_campaign_retry_leaves_the_old_message_its_campaign_and_the_refusal(self):
        campaign, recipient, message = self.failed()
        self.age_message(message, 25)
        campaign.action_retry()
        self.assertEqual((recipient.state, recipient.message_id.id), ('pending', False))
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_campaign_whose_only_send_was_released_cannot_be_deleted(self):
        campaign, recipient, message = self.failed(131042)
        self.assertEqual((campaign.state, recipient.state, recipient.dispatched_at), ('paused', 'pending', False))
        unsent = self.make_campaign()
        self.authenticate(self.campaigns_only.login, PASSWORD)
        listed = {item['id']: item['can_delete'] for item in self.api('GET', f'{BASE}/campaigns').json()['items']}
        self.assertEqual((listed[campaign.id], listed[unsent.id]), (False, True))
        path = f'{BASE}/campaigns/{campaign.id}'
        self.assertFalse(self.api('GET', path).json()['can_delete'])
        self.assertError(self.api('DELETE', path), 422, 'invalid')
        self.env.invalidate_all()
        self.assertEqual(message.campaign_id, campaign)
        with self.assertRaises(ValidationError):
            campaign.unlink()
        # The database refuses it too, whatever path the deletion takes.
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env.cr.execute('DELETE FROM liwan_inbox_campaign WHERE id = %s', [campaign.id])
        self.assert_refused_to_every_role(campaign, recipient, message)

    def test_a_campaign_whose_messages_were_never_sent_can_be_deleted_once_they_are_removed(self):
        self.make_contact()
        campaign = self.launched()
        self.run_campaigns()
        self.assertTrue(campaign.message_ids)
        campaign.action_pause()
        self.assertFalse(campaign.can_delete)
        self.run_campaigns()
        self.assertFalse(campaign.message_ids)
        self.authenticate(self.campaigns_only.login, PASSWORD)
        self.assertEqual(self.api('DELETE', f'{BASE}/campaigns/{campaign.id}').status_code, 204)

    def test_an_ordinary_failed_message_is_still_retried(self):
        conversation = self.deliver_from(self.make_contact())[0].conversation_id
        message = self.env[Message]._liwan_queue_template(conversation, self.make_template())
        message.delivery_state = 'failed'
        self.authenticate(self.manager.login, PASSWORD)
        response = self.api('POST', f'{BASE}/messages/{message.id}/retry')
        self.assertEqual((response.status_code, response.json()['delivery_state']), (200, 'queued'), response.text)
        self.assertIsNone(response.json()['campaign'])

    def test_a_test_send_is_not_a_campaign_message(self):
        message = self.make_campaign()._liwan_send_test(self.make_contact())
        self.assertFalse(message.campaign_id)
        message.delivery_state = 'failed'
        self.authenticate(self.manager.login, PASSWORD)
        response = self.api('POST', f'{BASE}/messages/{message.id}/retry')
        self.assertEqual((response.status_code, response.json()['delivery_state']), (200, 'queued'), response.text)

    def test_the_migration_backfills_the_origin_from_the_recipient_link(self):
        campaign, _recipient, message = self.dispatched()
        ordinary = self.make_campaign()._liwan_send_test(self.make_contact())
        message.campaign_id = False
        self.env.flush_all()
        migration = load_migration()
        fresh_install = MagicMock()
        migration.migrate(fresh_install, False)
        self.assertEqual(fresh_install.mock_calls, [])
        for _ in range(2):
            migration.migrate(self.env.cr, '19.0.1.40.0')
            self.env.invalidate_all()
            self.assertEqual(message.campaign_id, campaign)
            self.assertFalse(ordinary.campaign_id)
