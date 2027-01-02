# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from psycopg2.errors import (
    DeadlockDetected,
    LockNotAvailable,
    SerializationFailure,
    UniqueViolation,
)

from odoo import fields
from odoo.tests import tagged

from . import whatsapp_payloads as wa
from .common import PHONE_ID, LiwanInboxCase
from .test_event_retry import run_when_due
from .test_media_fetch import fetch_when_due
from odoo.addons.liwan_inbox.adapters import errors, whatsapp
from odoo.addons.liwan_inbox.models import batch
from odoo.addons.liwan_inbox.models.constants import MAX_ATTEMPTS, REPLY_WINDOWS
from odoo.addons.liwan_inbox.models.health_constants import HEALTH_KIND
from odoo.addons.liwan_inbox.models.inbound_service import LiwanInboxInbound


@tagged('post_install', '-at_install', 'liwan')
class TestEventProcessing(LiwanInboxCase):

    def deliver(self, data):
        event = self.store_event(self.channel, data)
        self.env['liwan.inbox.event']._liwan_run_events()
        return event

    def message(self, provider_id):
        return self.env['liwan.inbox.message'].search([('provider_message_id', '=', provider_id)])

    def test_an_inbound_text_creates_contact_identity_conversation_and_message(self):
        self.channel.team_id = self.team
        event = self.deliver(wa.inbound_text())
        self.assertEqual((event.state, event.attempts), ('done', 0))
        message = self.message('wamid.IN1')
        conversation = message.conversation_id
        self.assertEqual((message.direction, message.body, message.delivery_state), ('in', 'Hello', 'received'))
        self.assertEqual((conversation.state, conversation.unread, conversation.team_id), ('open', True, self.team))
        self.assertEqual((conversation.contact_id.name, conversation.contact_id.phone), ('Sara', '+966501112222'))
        self.assertEqual(conversation.identity_id.address, '966501112222')
        self.assertEqual(conversation.last_message_preview, 'Hello')
        self.assertEqual(conversation.reply_window_ends_at - conversation.last_inbound_at, REPLY_WINDOWS['whatsapp'])
        self.assertTrue(self.channel.last_event_at)

    def test_a_duplicate_delivery_creates_nothing_new(self):
        self.deliver(wa.inbound_text())
        self.deliver(wa.inbound_text())
        self.assertEqual(len(self.message('wamid.IN1')), 1)
        self.assertEqual(self.env['liwan.inbox.contact'].search_count([('phone', '=', '+966501112222')]), 1)

    def test_a_second_message_joins_the_open_conversation_and_reopens_a_resolved_one(self):
        self.deliver(wa.inbound_text())
        conversation = self.message('wamid.IN1').conversation_id
        conversation.state = 'resolved'
        self.deliver(wa.inbound_text('wamid.IN2', body='Still there?'))
        self.assertEqual(self.message('wamid.IN2').conversation_id, conversation)
        self.assertEqual(conversation.state, 'open')

    def test_a_message_after_close_opens_a_new_conversation(self):
        self.deliver(wa.inbound_text())
        first = self.message('wamid.IN1').conversation_id
        first.state = 'closed'
        self.deliver(wa.inbound_text('wamid.IN2'))
        second = self.message('wamid.IN2').conversation_id
        self.assertNotEqual(second, first)
        self.assertEqual(second.contact_id, first.contact_id)

    def test_a_later_status_event_updates_the_delivery_state_and_never_goes_back(self):
        conversation = self.make_conversation()
        outbound = self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'direction': 'out', 'body': 'x', 'delivery_state': 'sent',
            'provider_message_id': 'wamid.OUT1',
        })
        self.deliver(wa.status('wamid.OUT1', 'read'))
        self.assertEqual(outbound.delivery_state, 'read')
        self.deliver(wa.status('wamid.OUT1', 'delivered'))
        self.assertEqual(outbound.delivery_state, 'read')
        self.deliver(wa.status('wamid.OUT1', 'failed', error='Message undeliverable'))
        self.assertEqual((outbound.delivery_state, outbound.error), ('failed', 'Message undeliverable'))

    def test_media_is_downloaded_into_an_attachment(self):
        media = whatsapp.Media(content=b'jpeg-bytes', mimetype='image/jpeg')
        self.deliver(wa.inbound_media(caption='My receipt'))
        message = self.message('wamid.IMG1')
        with patch.object(whatsapp, 'fetch_media', return_value=media) as fetch:
            fetch_when_due(self.env, message)
        self.assertEqual(fetch.call_args.args[1], 'media-1')
        self.assertEqual(message.body, 'My receipt')
        attachment = self.env['ir.attachment'].search([('res_model', '=', message._name), ('res_id', '=', message.id)])
        self.assertEqual((attachment.raw, attachment.mimetype), (b'jpeg-bytes', 'image/jpeg'))

    def test_a_media_failure_keeps_the_message_and_records_the_error(self):
        event = self.deliver(wa.inbound_media(kind='audio'))
        message = self.message('wamid.IMG1')
        with patch.object(whatsapp, 'fetch_media', side_effect=errors.ProviderError('gone', retryable=False)):
            fetch_when_due(self.env, message)
        self.assertEqual((event.state, message.body, message.error), ('done', '[audio]', 'gone'))

    def test_a_broken_event_fails_and_is_retried_up_to_five_times(self):
        event = self.store_event(self.channel, '{"entry": "x"')
        for expected in range(1, 6):
            run_when_due(self.env, event)
            self.assertEqual((event.state, event.attempts), ('failed', expected))
        run_when_due(self.env, event)
        self.assertEqual(event.attempts, 5)
        self.assertTrue(event.error)

    def two_messages(self):
        raw = [
            {'id': provider_id, 'from': '966501112222', 'timestamp': str(wa.TIMESTAMP), 'type': 'text', 'text': {'body': 'Hi'}}
            for provider_id in ('wamid.GOOD', 'wamid.BAD')
        ]
        return wa.payload(PHONE_ID, contacts=[{'wa_id': '966501112222', 'profile': {'name': 'Sara'}}], messages=raw)

    def fail_bad_message(self):
        real = LiwanInboxInbound._liwan_ingest_message

        def ingest(model, channel, item):
            if item.provider_id == 'wamid.BAD':
                raise RuntimeError
            return real(model, channel, item)

        return patch.object(LiwanInboxInbound, '_liwan_ingest_message', ingest)

    def conflict_on(self, provider_id, times):
        """Storing the message `provider_id` loses a conflict `times` times, then works. Returns the calls and the patch."""
        real = LiwanInboxInbound._liwan_ingest_message
        calls = []

        def ingest(model, channel, item):
            conversation = real(model, channel, item)
            if item.provider_id == provider_id:
                calls.append(item.provider_id)
                if len(calls) <= times:
                    raise SerializationFailure
            return conversation

        patcher = patch.object(batch, 'CONFLICT_WAIT_SECONDS', 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls, patch.object(LiwanInboxInbound, '_liwan_ingest_message', ingest)

    def test_a_conflict_is_a_lost_race_and_no_other_database_error(self):
        for error in (SerializationFailure(), DeadlockDetected(), LockNotAvailable()):
            self.assertTrue(batch.is_conflict(error), type(error).__name__)
        for error in (None, UniqueViolation(), RuntimeError()):
            self.assertFalse(batch.is_conflict(error), type(error).__name__)

    def test_an_event_that_loses_one_conflict_is_replayed_in_the_same_run(self):
        calls, conflict = self.conflict_on('wamid.IN1', times=1)
        with conflict:
            event = self.deliver(wa.inbound_text())
        self.assertEqual((event.state, event.attempts, event.error), ('done', 0, False))
        self.assertEqual((len(calls), len(self.message('wamid.IN1'))), (2, 1))

    def test_an_event_that_keeps_losing_waits_for_the_next_run_with_no_attempt_counted(self):
        calls, conflict = self.conflict_on('wamid.IN1', times=100)
        with conflict:
            event = self.deliver(wa.inbound_text())
            self.assertEqual(len(calls), 1 + batch.CONFLICT_REPLAYS)
            for _ in range(MAX_ATTEMPTS):
                self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((event.state, event.attempts, event.error), ('pending', 0, False))
        self.assertFalse(self.message('wamid.IN1'))
        self.assertFalse(self.bells())
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((event.state, event.attempts), ('done', 0))
        self.assertEqual(len(self.message('wamid.IN1')), 1)

    def test_a_conflict_on_one_item_replays_the_whole_delivery_and_stores_each_message_once(self):
        event = self.store_event(self.channel, self.two_messages())
        calls, conflict = self.conflict_on('wamid.BAD', times=1)
        with conflict:
            self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((event.state, event.attempts, event.error), ('done', 0, False))
        self.assertEqual((len(calls), len(self.message('wamid.GOOD')), len(self.message('wamid.BAD'))), (2, 1, 1))
        self.assertEqual(self.env['liwan.inbox.contact'].search_count([('phone', '=', '+966501112222')]), 1)

    def test_a_conflict_is_not_replayed_past_the_cron_time_budget(self):
        calls, conflict = self.conflict_on('wamid.IN1', times=1)
        # The batch starts with time left; the commit after the conflict finds less than the reservation.
        self.commits.side_effect = [60.0, 2.0, 2.0]
        with conflict:
            event = self.deliver(wa.inbound_text())
        self.assertEqual((len(calls), event.state, event.attempts), (1, 'pending', 0))

    def bells(self):
        return self.env['mail.message'].sudo().search([
            ('liwan_notification_kind', '=', HEALTH_KIND), ('model', '=', 'liwan.inbox.channel'), ('res_id', '=', self.channel.id),
        ])

    def test_a_bad_message_does_not_lose_the_good_one_of_its_payload(self):
        event = self.store_event(self.channel, self.two_messages())
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual(len(self.message('wamid.GOOD')), 1)
        self.assertFalse(self.message('wamid.BAD'))
        self.assertEqual((event.state, event.attempts, event.error), ('failed', 1, 'item 2: RuntimeError'))

    def test_the_final_failure_rings_the_channel_managers_once(self):
        event = self.store_event(self.channel, self.two_messages())
        channel_model = type(self.env['liwan.inbox.channel'])
        with self.fail_bad_message(), patch.object(
            channel_model, '_liwan_notify_event_failed', autospec=True, side_effect=channel_model._liwan_notify_event_failed,
        ) as ring:
            for _ in range(MAX_ATTEMPTS - 1):
                run_when_due(self.env, event)
            self.assertFalse(self.bells())
            run_when_due(self.env, event)
            run_when_due(self.env, event)
        self.assertEqual(ring.call_count, 1)
        self.assertTrue(self.bells())
        self.assertEqual(set(self.bells().mapped('liwan_inbox_channel_id')), {self.channel.id})
        # Each retry re-applies only the failed item: the good one of the delivery is still stored exactly once.
        self.assertEqual(len(self.message('wamid.GOOD')), 1)
        self.assertFalse(self.message('wamid.BAD'))

    def test_a_failing_failure_report_does_not_stop_the_batch(self):
        events = self.store_event(self.channel, '{"one": 1') | self.store_event(self.channel, '{"two": 2')
        reported = []

        message = 'report failed'

        def failing_report(model, event, error):
            reported.append(event.id)
            raise RuntimeError(message)

        with patch.object(type(self.env['liwan.inbox.event']), '_liwan_record_failure', failing_report):
            self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual(sorted(reported), sorted(events.ids), 'both items were attempted despite the failing report')

    def test_a_failed_delivery_is_reprocessed_without_reapplying_the_good_items(self):
        event = self.store_event(self.channel, self.two_messages())
        with self.fail_bad_message():
            for _ in range(MAX_ATTEMPTS):
                run_when_due(self.env, event)
        self.assertEqual((event.state, event.attempts), ('failed', MAX_ATTEMPTS))
        event._liwan_reprocess()
        self.assertEqual((event.state, event.attempts, event.error), ('pending', 0, False))
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        # The retry applies only the item that failed; the stored one is skipped by its provider id.
        self.assertEqual(len(self.message('wamid.GOOD')), 1)
        self.assertFalse(self.message('wamid.BAD'))

    def test_an_event_that_is_not_failed_is_not_reprocessed(self):
        event = self.store_event(self.channel, wa.inbound_text())
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual(event.state, 'done')
        self.assertFalse(event._liwan_reprocess())

    def consent_contact(self, name='Sara'):
        contact = self.env['liwan.inbox.contact'].create({
            'name': name, 'phone': '+966501112222', 'company_id': self.channel.owner_company_id.id,
        })
        self.env['liwan.inbox.contact.identity'].create({
            'contact_id': contact.id, 'channel_kind': 'whatsapp', 'address': '966501112222',
            'company_id': self.channel.owner_company_id.id,
        })
        return contact

    def preference_payload(self, value):
        data = self.two_messages()
        data['entry'][0]['changes'][0]['value']['user_preferences'] = [{
            'wa_id': '966501112222', 'category': 'marketing_messages', 'value': value,
            'timestamp': str(wa.TIMESTAMP),
        }]
        return data

    def test_a_replayed_stop_is_recorded_once(self):
        contact = self.consent_contact()
        event = self.store_event(self.channel, self.preference_payload('stop'))
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((contact.marketing_consent, len(contact.consent_ids)), ('opted_out', 1))
        event._liwan_reprocess()
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        # The replay of the same delivery must not append a second opt-out or touch the stored good message.
        self.assertEqual((contact.marketing_consent, len(contact.consent_ids)), ('opted_out', 1))
        self.assertEqual(len(self.message('wamid.GOOD')), 1)

    def test_a_replayed_resume_does_not_withdraw_an_older_opt_out(self):
        contact = self.consent_contact()
        contact._liwan_record_consent('opted_out', 'whatsapp', provider_at=fields.Datetime.now() - timedelta(days=2))
        contact._liwan_record_consent('opted_out', 'whatsapp', provider_at=fields.Datetime.now() - timedelta(days=1))
        event = self.store_event(self.channel, self.preference_payload('resume'))
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual(len(contact.consent_ids.filtered('resumed')), 1)
        self.assertEqual(contact.marketing_consent, 'opted_out')
        event._liwan_reprocess()
        with self.fail_bad_message():
            self.env['liwan.inbox.event']._liwan_run_events()
        # The replayed resume is the same provider timestamp: it withdraws no older opt-out.
        self.assertEqual(len(contact.consent_ids.filtered('resumed')), 1)
        self.assertEqual(contact.marketing_consent, 'opted_out')

    def test_a_cron_time_budget_stops_the_batch_and_leaves_the_rest(self):
        events = [self.store_event(self.channel, wa.inbound_text(f'wamid.B{n}')) for n in range(3)]
        # The first two items fit the cron's budget; the remaining time then falls under the reservation.
        self.commits.side_effect = [60.0, 60.0, 2.0]
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual([event.state for event in events], ['done', 'done', 'pending'])
        self.commits.side_effect = None
        self.commits.return_value = float('inf')
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual([event.state for event in events], ['done', 'done', 'done'])
