# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A channel kind whose module is off is closed in both directions; what it stored stays readable and what it queued waits.

An operator's switch-off leaves the module key in the retained-read list, so every case switches it off that way.
"""
import json
import os
import time
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

import requests

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from . import tiktok_payloads as tt
from . import whatsapp_payloads as wa
from .automation_common import RULE_BODY
from .campaign_common import SENT_IDS, CampaignCase
from .health_common import meta
from .test_media_fetch import IMAGE, fetch_when_due, files_of
from .test_twilio_transport import INBOUND, PUBLIC_URL, TOKEN, make_twilio_channel
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.adapters import tiktok, whatsapp
from odoo.addons.liwan_inbox.models import message_outbox
from odoo.addons.liwan_inbox.models.automation import NOTE_LIMIT, NOTE_WELCOME
from odoo.addons.liwan_inbox.models.constants import (
    CAMPAIGNS_FEATURE,
    CHANNEL_FEATURES,
    HOOK_PATHS,
    INBOX_FEATURE,
    TIKTOK_FEATURE,
    WHATSAPP_FEATURE,
)
from odoo.addons.liwan_inbox.models.message_media_fetch import MediaRun
from odoo.addons.liwan_integrations_sa.providers.twilio import signature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

BASE = '/api/v1/inbox'
TIKTOK_APP = {
    'LIWAN_TIKTOK_CLIENT_KEY': tt.CLIENT_KEY,
    'LIWAN_TIKTOK_CLIENT_SECRET': tt.CLIENT_SECRET,
    'LIWAN_TIKTOK_REDIRECT_URI': 'https://liwan.test/api/v1/inbox/tiktok/callback',
}


class ChannelModuleCase(CampaignCase):
    """One connected channel and one answerable conversation of every channel kind."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env_patch = patch.dict(os.environ, TIKTOK_APP)
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        cls.settings.visibility_policy = 'all'
        cls.channels = {'whatsapp': cls.channel, 'tiktok': cls.make_tiktok_channel(business_id=tt.BUSINESS_ID)}
        cls.conversations = {
            kind: cls.make_conversation(channel=channel, provider_conversation_id=kind == 'tiktok' and tt.CONVERSATION_ID)
            for kind, channel in cls.channels.items()
        }
        for kind, conversation in cls.conversations.items():
            conversation.message_ids.provider_message_id = f'{kind}-inbound'

    def switch_off(self, key, retained=True):
        """Switch KEY off as an operator does (still readable), or as a module that only a trial had (not RETAINED)."""
        set_probe_feature(self, key=key, enabled=False, retained=retained)
        entitlement = self.env['liwan.entitlement.service']
        self.assertEqual((entitlement._liwan_feature_included(key), entitlement._liwan_feature_read(key)), (False, retained))

    def switch_on(self, key):
        set_probe_feature(self, key=key, enabled=True)

    def assertNotIncluded(self, response, key):
        self.assertError(response, 403, 'feature_not_included')
        self.assertEqual(response.json()['details']['feature'], key)

    def queued(self, kind, **values):
        conversation = self.conversations[kind]
        return self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'direction': 'out', 'body': 'Hi', 'delivery_state': 'queued',
            'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1), **values,
        })

    def outbound(self):
        return self.env['liwan.inbox.message'].search_count([('direction', '=', 'out')])

    @contextmanager
    def providers(self):
        """Every outbound transport of both kinds; yields the calls made, each as (kind, what)."""
        calls = []

        def whatsapp_answer(_method, _url, **kwargs):
            calls.append(('whatsapp', (kwargs.get('json') or {}).get('type') or 'status'))
            return meta({'success': True, 'messages': [{'id': f'wamid.OUT{next(SENT_IDS)}'}]})

        def tiktok_text(*_args):
            calls.append(('tiktok', 'text'))
            return f'tiktok-out-{next(SENT_IDS)}'

        with patch.object(requests, 'request', side_effect=whatsapp_answer), \
                patch.object(tiktok, 'send_text', side_effect=tiktok_text), \
                patch.object(tiktok, 'send_action', side_effect=lambda _credentials, _target, action: calls.append(('tiktok', action))):
            yield calls

    def run_queue(self):
        with self.providers() as calls:
            self.env['liwan.inbox.message']._liwan_run_outbox()
        self.env.invalidate_all()
        return calls


@tagged('post_install', '-at_install', 'liwan')
class TestChannelModuleInbound(ChannelModuleCase):

    def test_every_channel_kind_is_covered(self):
        self.assertEqual(set(self.channels), set(CHANNEL_FEATURES))

    def post_delivery(self, kind):
        """One correctly signed customer message to the webhook of `kind`."""
        if kind == 'tiktok':
            raw = json.dumps(tt.receive_text()).encode()
            signed = {'Tiktok-Signature': tt.signed(raw, tt.CLIENT_SECRET, int(time.time()))}
        else:
            raw = wa.body_of(wa.inbound_text())
            signed = {'X-Hub-Signature-256': wa.sign(raw)}
        return self.url_open(HOOK_PATHS[kind], data=raw, headers={'Content-Type': 'application/json', **signed}, method='POST')

    def events(self):
        return self.env['liwan.inbox.event'].search_count([])

    def test_a_signed_delivery_is_refused_and_not_stored(self):
        before = self.events()
        for kind, key in CHANNEL_FEATURES.items():
            for retained in (True, False):
                with self.subTest(kind=kind, retained=retained):
                    self.switch_off(key, retained=retained)
                    self.assertNotIncluded(self.post_delivery(kind), key)
                    self.assertEqual(self.events(), before)
            self.switch_on(key)

    def test_the_handshake_and_a_twilio_delivery_are_refused(self):
        make_twilio_channel(self.env)
        token = self.verify_token(self.channel)
        before = self.events()
        self.switch_off(WHATSAPP_FEATURE)
        handshake = f'{HOOK_PATHS["whatsapp"]}?hub.mode=subscribe&hub.verify_token={token}&hub.challenge=1158201444'
        self.assertNotIncluded(self.url_open(handshake), WHATSAPP_FEATURE)
        form = {**INBOUND, 'Body': 'Hello', 'NumMedia': '0'}
        response = self.url_open(HOOK_PATHS['whatsapp'], data=urlencode(form), method='POST', headers={
            'Content-Type': 'application/x-www-form-urlencoded', 'X-Twilio-Signature': signature.compute(TOKEN, PUBLIC_URL, form),
        })
        self.assertNotIncluded(response, WHATSAPP_FEATURE)
        self.assertEqual(self.events(), before)

    def test_the_application_off_closes_every_webhook(self):
        # Each webhook names its module alone: a policy that opens a module of a closed application cannot be stored.
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            profile.features = {**profile.features, INBOX_FEATURE: False}
        before = self.events()
        self.switch_off(INBOX_FEATURE)
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind):
                self.switch_off(key)
                self.assertNotIncluded(self.post_delivery(kind), key)
        self.assertEqual(self.events(), before)

    def test_an_unpaid_or_expired_tenant_still_receives(self):
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
        states = {
            'payment_suspended': {'status': 'suspended', 'suspension_reason': 'non_payment'},
            'expired': {'status': 'active', 'suspension_reason': False, 'valid_until': fields.Date.today() - timedelta(days=1)},
        }
        for state, values in states.items():
            profile.write(values)
            self.assertEqual(self.env['liwan.entitlement.service']._liwan_effective_state(), state)
            for kind in CHANNEL_FEATURES:
                with self.subTest(state=state, kind=kind):
                    self.env['liwan.inbox.event'].search([]).unlink()
                    response = self.post_delivery(kind)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(self.env['liwan.inbox.event'].search([]).channel_id, self.channels[kind])

    def test_a_file_waits_while_the_module_is_off_with_no_attempt_counted(self):
        adapters = {'whatsapp': whatsapp, 'tiktok': tiktok}
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind), patch.object(adapters[kind], 'fetch_media', return_value=IMAGE) as provider:
                message = self.conversations[kind].message_ids
                message.kind = 'image'
                message._liwan_expect_media('media-1')
                due = message.media_fetch_next_at
                self.switch_off(key)
                fetch_when_due(self.env, message)
                message._liwan_fetch_media(MediaRun())  # switched off after the batch was read
                self.assertEqual(
                    (provider.call_count, message.media_fetch_attempts, message.media_fetch_next_at, message.error), (0, 0, due, False),
                )
                self.switch_on(key)
                fetch_when_due(self.env, message)
                self.assertEqual(files_of(message).raw, IMAGE.content)


@tagged('post_install', '-at_install', 'liwan')
class TestChannelModuleOutbound(ChannelModuleCase):

    def test_a_new_reply_and_a_retry_are_refused_while_the_thread_stays_usable(self):
        self.login(self.agent)
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind):
                conversation = self.conversations[kind]
                failed = self.queued(kind, delivery_state='failed', error='down')
                self.switch_off(key)
                before = self.outbound()
                path = f'{BASE}/conversations/{conversation.id}'
                self.assertNotIncluded(self.api('POST', f'{path}/messages', {'body': 'Hi'}), key)
                self.assertNotIncluded(self.api('POST', f'{BASE}/messages/{failed.id}/retry', {}), key)
                self.assertEqual((self.outbound(), self.reload(failed).delivery_state), (before, 'failed'))
                self.assertEqual(self.get(f'{path}/messages').status_code, 200)
                self.assertEqual(self.api('POST', f'{path}/notes', {'body': 'Call back'}).status_code, 200)
                self.assertEqual(self.patch_conversation(conversation, {'state': 'pending'}).status_code, 200)

    def test_a_template_a_reaction_and_a_campaign_test_are_refused(self):
        conversation = self.conversations['whatsapp']
        inbound = conversation.message_ids
        template = self.make_template()
        campaign, contact = self.make_campaign(), self.make_contact()
        self.switch_off(WHATSAPP_FEATURE)
        before = self.outbound()
        self.login(self.agent)
        self.assertNotIncluded(
            self.api('POST', f'{BASE}/conversations/{conversation.id}/messages', {'template_id': template.id, 'params': []}),
            WHATSAPP_FEATURE,
        )
        self.assertNotIncluded(self.api('POST', f'{BASE}/messages/{inbound.id}/reaction', {'emoji': '\N{THUMBS UP SIGN}'}), WHATSAPP_FEATURE)
        self.login(self.campaigns_only)
        self.assertNotIncluded(
            self.api('POST', f'{BASE}/campaigns/{campaign.id}/test', {'contact_id': contact.id}), WHATSAPP_FEATURE,
        )
        self.reload(inbound)
        self.assertEqual((self.outbound(), inbound.agent_reaction, inbound.agent_reaction_pending), (before, False, False))

    def test_typing_and_read_receipts_are_skipped_in_silence(self):
        self.login(self.agent)
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind):
                conversation = self.conversations[kind]
                conversation.unread = True
                self.switch_off(key)
                path = f'{BASE}/conversations/{conversation.id}'
                self.assertEqual(self.api('POST', f'{path}/typing', {}).status_code, 204)
                self.assertEqual(self.api('POST', f'{path}/read', {}).status_code, 204)
                self.env.invalidate_all()
                self.assertEqual((conversation.typing_pending, conversation.unread), (False, False))
                self.assertFalse(conversation.message_ids.read_receipt)

    def test_queued_work_waits_unchanged_and_leaves_once_the_module_is_on_again(self):
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind):
                message = self.queued(kind)
                inbound = self.conversations[kind].message_ids.filtered(lambda row: row.direction == 'in')
                # Only WhatsApp carries an agent's reaction.
                inbound.write({
                    'read_receipt': 'pending',
                    **({'agent_reaction': '\N{THUMBS UP SIGN}', 'agent_reaction_pending': True} if kind == 'whatsapp' else {}),
                })
                self.switch_off(key)
                self.assertEqual(self.run_queue(), [])
                self.assertEqual((message.delivery_state, message.attempts, message.error, message.send_token), ('queued', 0, False, False))
                self.assertEqual((inbound.read_receipt, inbound.receipt_attempts), ('pending', 0))
                self.assertEqual((inbound.agent_reaction_pending, inbound.reaction_attempts), (kind == 'whatsapp', 0))
                self.switch_on(key)
                sent = {'whatsapp': ['text', 'reaction', 'status'], 'tiktok': ['text', 'MARK_READ']}[kind]
                self.assertEqual(self.run_queue(), [(kind, what) for what in sent])
                self.assertEqual((message.delivery_state, inbound.read_receipt, inbound.agent_reaction_pending), ('sent', 'sent', False))
                self.assertEqual(self.run_queue(), [])

    def test_held_rows_do_not_fill_the_batch_of_an_open_kind(self):
        kinds = list(CHANNEL_FEATURES)
        for held, open_kind in (kinds, reversed(kinds)):
            with self.subTest(held=held):
                inbound = {kind: self.conversations[kind].message_ids.filtered(lambda row: row.direction == 'in') for kind in kinds}
                (inbound[held] | inbound[open_kind]).write({'read_receipt': 'pending'})
                waiting = self.queued(held, next_attempt_at=fields.Datetime.now() - timedelta(hours=1))
                message = self.queued(open_kind)
                self.switch_off(CHANNEL_FEATURES[held])
                with patch.object(message_outbox, 'OUTBOX_BATCH', 1):
                    self.run_queue()
                self.assertEqual((waiting.delivery_state, message.delivery_state), ('queued', 'sent'))
                self.assertEqual((inbound[held].read_receipt, inbound[open_kind].read_receipt), ('pending', 'sent'))
                self.switch_on(CHANNEL_FEATURES[held])
                self.run_queue()

    def test_a_module_switched_off_during_a_run_holds_the_rest_of_the_batch(self):
        first, second = self.queued('whatsapp'), self.queued('whatsapp')

        def send_then_switch_off(*_args, **_kwargs):
            self.switch_off(WHATSAPP_FEATURE)
            return meta({'messages': [{'id': 'wamid.LAST'}]})

        with patch.object(requests, 'request', side_effect=send_then_switch_off) as request:
            self.env['liwan.inbox.message']._liwan_run_outbox()
        self.env.invalidate_all()
        self.assertEqual(request.call_count, 1)
        self.assertEqual((first.delivery_state, second.delivery_state), ('sent', 'queued'))
        self.assertEqual((second.attempts, second.error, second.send_token), (0, False, False))

    def test_a_module_switched_off_between_two_signals_holds_the_second(self):
        """A reaction (WhatsApp only) and a read receipt caught in the same batch as the switch-off wait like a message."""
        signals = [
            ('whatsapp', {'agent_reaction': '\N{THUMBS UP SIGN}', 'agent_reaction_pending': True}, 'reaction_attempts'),
            *((kind, {'read_receipt': 'pending'}, 'receipt_attempts') for kind in CHANNEL_FEATURES),
        ]
        for kind, signal, attempts in signals:
            with self.subTest(kind=kind, signal=attempts):
                key, state = CHANNEL_FEATURES[kind], next(reversed(signal))
                other = self.make_conversation(channel=self.channels[kind], provider_conversation_id=kind == 'tiktok' and 'conv+2')
                other.message_ids.provider_message_id = f'{kind}-{attempts}'
                rows = self.conversations[kind].message_ids.filtered(lambda row: row.direction == 'in') | other.message_ids
                rows.write(signal)
                calls = []

                def send_then_switch_off(*_args, **_kwargs):
                    calls.append(kind)
                    self.switch_off(key)
                    return meta({'success': True})

                with patch.object(requests, 'request', side_effect=send_then_switch_off), \
                        patch.object(tiktok, 'send_action', side_effect=send_then_switch_off):
                    self.env['liwan.inbox.message']._liwan_run_outbox()
                self.env.invalidate_all()
                self.assertEqual(len(calls), 1)
                held = rows.filtered(lambda row: row[state] == signal[state])
                self.assertEqual(len(held), 1)
                self.assertEqual({name: held[name] for name in signal}, signal)
                self.assertEqual(held[attempts], 0)
                self.switch_on(key)
                self.assertEqual(len(self.run_queue()), 1)
                self.assertNotEqual(held[state], signal[state])

    def queued_campaign(self):
        """A running campaign whose two recipients are queued and not sent."""
        audience = self.env['liwan.inbox.audience'].create({'name': 'Customers', 'tag_ids': [(6, 0, self.other_tag.ids)]})
        self.make_contact(tags=self.other_tag)
        self.make_contact(tags=self.other_tag)
        campaign = self.launched(audience=audience)
        self.run_campaigns(2)
        self.assertEqual(campaign.recipient_ids.mapped('state'), ['queued', 'queued'])
        return campaign

    def test_campaigns_switched_off_during_a_run_hold_the_rest_of_the_batch(self):
        campaign = self.queued_campaign()

        def send_then_switch_off(*_args, **_kwargs):
            self.switch_off(CAMPAIGNS_FEATURE)
            return meta({'messages': [{'id': f'wamid.OUT{next(SENT_IDS)}'}]})

        with patch.object(requests, 'request', side_effect=send_then_switch_off) as request:
            self.env['liwan.inbox.message']._liwan_run_outbox()
        self.env.invalidate_all()
        self.assertEqual(request.call_count, 1)
        self.assertEqual(sorted(campaign.recipient_ids.mapped('state')), ['queued', 'sent'])
        held = campaign.recipient_ids.message_id.filtered(lambda row: row.delivery_state == 'queued')
        self.assertEqual((held.attempts, held.error, held.send_token), (0, False, False))
        self.switch_on(CAMPAIGNS_FEATURE)
        self.assertEqual(self.run_queue(), [('whatsapp', 'template')])
        self.assertEqual(held.delivery_state, 'sent')

    def test_queued_campaign_messages_wait_for_both_modules(self):
        campaign = self.queued_campaign()
        recipients = campaign.recipient_ids
        messages = recipients.message_id
        for key in (WHATSAPP_FEATURE, CAMPAIGNS_FEATURE):
            with self.subTest(key=key):
                self.switch_off(key)
                self.assertEqual(self.run_queue(), [])
                self.assertEqual(campaign.state, 'running')
                self.assertEqual(recipients.mapped('state'), ['queued', 'queued'])
                self.assertEqual([(row.delivery_state, row.attempts, row.send_token) for row in messages], [('queued', 0, False)] * 2)
                self.switch_on(key)
        self.assertEqual(self.run_queue(), [('whatsapp', 'template')] * 2)
        self.assertEqual(messages.mapped('delivery_state'), ['sent', 'sent'])

    def test_a_switched_off_campaigns_module_leaves_agent_replies_alone(self):
        message = self.queued('whatsapp')
        self.switch_off(CAMPAIGNS_FEATURE)
        self.assertEqual(self.run_queue(), [('whatsapp', 'text')])
        self.assertEqual(message.delivery_state, 'sent')

    def test_the_connection_test_is_refused_and_records_no_failure(self):
        self.login(self.manager)
        for kind, key in CHANNEL_FEATURES.items():
            with self.subTest(kind=kind):
                channel = self.channels[kind]
                self.switch_off(key)
                transport = MagicMock(return_value=meta({}))
                with patch.object(requests, 'request', transport), patch.object(requests, 'get', transport), \
                        patch.object(requests, 'post', transport):
                    response = self.api('POST', f'{BASE}/channels/{channel.id}/test', {})
                self.assertNotIncluded(response, key)
                transport.assert_not_called()
                self.reload(channel)
                self.assertEqual((channel.state, channel.last_error), ('connected', False))


@tagged('post_install', '-at_install', 'liwan')
class TestChannelModuleTikTokJobs(ChannelModuleCase):

    def test_a_history_import_caught_by_a_switch_off_waits(self):
        channels = self.channels['tiktok'] | self.make_tiktok_channel(business_id='business-open-id-2')
        Sync = self.env['liwan.inbox.tiktok.sync']
        first, second = (Sync.create({'channel_id': channel.id}) for channel in channels)

        def read_then_switch_off(*_args):
            self.switch_off(TIKTOK_FEATURE)
            return [], None

        with patch.object(tiktok, 'list_conversations', side_effect=read_then_switch_off) as listed:
            Sync._liwan_run_tiktok_sync()
        self.assertEqual(listed.call_count, 1)
        self.assertEqual((first.state, first.phase), ('running', 'stranger'))
        self.assertEqual((second.state, second.phase, second.error, second.started_at), ('queued', 'single', False, False))
        self.switch_on(TIKTOK_FEATURE)
        with patch.object(tiktok, 'list_conversations', return_value=([], None)):
            Sync._liwan_run_tiktok_sync()
        self.assertEqual((second.state, second.phase), ('running', 'stranger'))

    def test_a_queued_suggested_question_caught_by_a_switch_off_stays_queued(self):
        Shortcut = self.env['liwan.inbox.tiktok.shortcut']
        first, second = Shortcut.create([
            {'channel_id': self.channels['tiktok'].id, 'kind': 'question', 'question': question, 'answer': 'Yes.'}
            for question in ('Do you deliver?', 'Are you open?')
        ])

        def push_then_switch_off(*_args):
            self.switch_off(TIKTOK_FEATURE)
            return 'am-1'

        with patch.object(tiktok, 'create_auto_message', side_effect=push_then_switch_off) as create:
            Shortcut._liwan_run_pushes()
        self.assertEqual(create.call_count, 1)
        self.assertEqual((first.audit, first.provider_id), ('reviewing', 'am-1'))
        self.assertEqual((second.audit, second.provider_id, second.sync_error), ('draft', False, False))
        self.switch_on(TIKTOK_FEATURE)
        with patch.object(tiktok, 'create_auto_message', return_value='am-2'):
            Shortcut._liwan_run_pushes()
        self.assertEqual((second.audit, second.provider_id), ('reviewing', 'am-2'))


@tagged('post_install', '-at_install', 'liwan')
class TestChannelModuleAutomation(ChannelModuleCase):

    def deliver_accepted(self, kind):
        """Process a customer message whose webhook delivery was stored before the module went off."""
        channel, provider_id = self.channels[kind], f'accepted-{kind}'
        if kind == 'whatsapp':
            event = self.store_event(channel, wa.inbound_text(provider_id=provider_id))
        else:
            event = self.store_event(channel, tt.receive_text(message_id=provider_id))
        self.switch_off(CHANNEL_FEATURES[kind])
        # The fixtures carry a fixed old timestamp: a message of any age is answered here, so only the module decides.
        with patch.dict('odoo.addons.liwan_inbox.models.automation.REPLY_WINDOWS', dict.fromkeys(CHANNEL_FEATURES, timedelta(days=36500))), \
                patch.object(tiktok, 'image_send_capable', return_value=False):
            event._liwan_process()
        self.assertEqual((event.state, event.error), ('done', False))
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', provider_id)])
        self.assertEqual(len(message), 1)
        return message.conversation_id

    def test_an_accepted_delivery_is_recorded_and_answered_by_nothing(self):
        self.make_rule(match_kind='any', reply={'body': 'rule reply'}, tag_ids=[(6, 0, self.other_tag.ids)])
        self.set_text('welcome', 'Welcome')
        for kind in CHANNEL_FEATURES:
            with self.subTest(kind=kind):
                conversation = self.deliver_accepted(kind)
                self.assertFalse(conversation.message_ids.filtered(lambda row: row.direction == 'out'))
                notes = self.notes(conversation)
                self.assertNotIn(NOTE_LIMIT, notes)
                self.assertNotIn(NOTE_WELCOME, notes)
                # The rule itself ran: only its reply is dropped.
                self.assertEqual(conversation.tag_ids, self.other_tag)

    def test_a_resolved_conversation_gets_no_survey(self):
        conversation = self.conversations['whatsapp']
        self.channel.csat_enabled = True
        self.switch_off(WHATSAPP_FEATURE)
        self.login(self.agent)
        response = self.patch_conversation(conversation, {'state': 'resolved'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((self.reload(conversation).state, len(self.automated(conversation))), ('resolved', 0))

    def test_a_stop_keyword_is_recorded_without_a_confirmation(self):
        contact = self.make_contact()
        self.switch_off(WHATSAPP_FEATURE)
        message, _event = self.deliver_from(contact, 'stop')
        self.assertEqual((contact.marketing_consent, contact.marketing_consent_source), ('opted_out', 'keyword'))
        self.assertFalse(self.automated(message.conversation_id))

    def test_a_tiktok_welcome_is_switched_off_at_tiktok_with_the_module_off(self):
        channel = self.channels['tiktok']
        self.login(self.manager)
        path = f'{BASE}/channels/{channel.id}/automation'
        # The switch alone, and the whole block of the form with its stored values.
        for retained, block in (
            (True, {'enabled': False}), (False, {'enabled': False}),
            (True, {'enabled': False, 'idle_days': 0, 'content': {'body': 'Welcome'}}),
        ):
            with self.subTest(retained=retained, block=block):
                self.switch_on(TIKTOK_FEATURE)
                with patch.object(tiktok, 'create_auto_message', return_value='am-welcome'), patch.object(tiktok, 'update_auto_message'):
                    channel._liwan_set_auto_message('welcome', {'body': 'Welcome'})
                    channel.write({'welcome_enabled': True, 'tiktok_welcome_id': 'am-welcome'})
                self.switch_off(TIKTOK_FEATURE, retained=retained)
                with patch.object(tiktok, 'set_auto_message_status') as status:
                    response = self.api('PATCH', path, {'welcome': block})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([call.args[1:] for call in status.call_args_list], [('WELCOME_MESSAGE', False)])
                self.assertFalse(self.reload(channel).welcome_enabled)

    def test_a_closed_channel_takes_no_automation_change(self):
        self.login(self.manager)
        changes = (
            {'away': {'enabled': True, 'content': {'body': 'Closed'}}}, {'csat': {'enabled': True}}, {'welcome': {'content': {'body': 'Hi'}}},
        )
        for kind, channel in self.channels.items():
            self.switch_off(CHANNEL_FEATURES[kind])
            path = f'{BASE}/channels/{channel.id}/automation'
            stored = self.get(path).json()
            for change in changes:
                with self.subTest(kind=kind, change=change):
                    self.assertNotIncluded(self.api('PATCH', path, change), CHANNEL_FEATURES[kind])
            self.assertEqual(self.get(path).json(), stored)

    def test_a_rule_of_a_closed_channel_is_deleted_but_never_edited(self):
        self.login(self.manager)
        for kind, channel in self.channels.items():
            rule, everywhere = (self.make_rule(match_kind='any', channel_id=channel_id) for channel_id in (channel.id, False))
            self.switch_off(CHANNEL_FEATURES[kind])
            path, other = f'{BASE}/rules/{rule.id}', f'{BASE}/rules/{everywhere.id}'
            with self.subTest(kind=kind):
                for change in ({'name': 'Renamed'}, {'active': False}, {'channel_id': None}):
                    self.assertNotIncluded(self.api('PATCH', path, change), CHANNEL_FEATURES[kind])
                self.assertEqual((self.reload(rule).name, rule.active, rule.channel_id), ('rule', True, channel))
                # A rule of every channel stays editable, and cannot be moved to the closed one.
                self.assertEqual(self.api('PATCH', other, {'name': 'Renamed'}).status_code, 200)
                self.assertNotIncluded(self.api('PATCH', other, {'channel_id': channel.id}), CHANNEL_FEATURES[kind])
                self.assertNotIncluded(self.api('POST', f'{BASE}/rules', {**RULE_BODY, 'channel_id': channel.id}), CHANNEL_FEATURES[kind])
                self.assertEqual(self.api('DELETE', path).status_code, 204)

    def test_a_closed_channel_rings_no_first_reply_alert(self):
        self.settings.first_response_alert_minutes = 1
        for kind, conversation in self.conversations.items():
            with self.subTest(kind=kind):
                conversation.first_response_alerted = False
                self.switch_off(CHANNEL_FEATURES[kind])
                self.env['liwan.inbox.conversation']._liwan_run_first_response_alerts()
                self.assertFalse(conversation.first_response_alerted)
                self.switch_on(CHANNEL_FEATURES[kind])
                self.env['liwan.inbox.conversation']._liwan_run_first_response_alerts()
                self.assertTrue(conversation.first_response_alerted)

    def test_sending_back_the_stored_welcome_changes_nothing(self):
        channel = self.channels['tiktok']
        channel._liwan_set_auto_message('welcome', {'body': 'Welcome'})
        self.switch_off(TIKTOK_FEATURE)
        self.login(self.manager)
        # (enabled, TikTok's own item): switched off but still held by TikTok, live, and never sent to TikTok.
        for enabled, held in ((False, 'am-welcome'), (True, 'am-welcome'), (False, False)):
            with self.subTest(enabled=enabled, held=held):
                self.env.cr.execute(
                    'UPDATE liwan_inbox_channel SET welcome_enabled = %s, tiktok_welcome_id = %s WHERE id = %s',
                    [enabled, held or None, channel.id],
                )
                self.env.invalidate_all()
                welcome = {'enabled': enabled, 'content': {'body': 'Welcome'}}
                path = f'{BASE}/channels/{channel.id}/automation'
                with patch.object(requests, 'request') as request:
                    response = self.api('PATCH', path, {'welcome': welcome})
                    refused = self.api('PATCH', path, {'welcome': welcome, 'away': {'content': {'body': 'We are closed'}}})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIncluded(refused, TIKTOK_FEATURE)
                request.assert_not_called()
                self.reload(channel)
                self.assertEqual((channel.welcome_enabled, channel._liwan_auto_message('away').body), (enabled, False))

    def test_a_real_change_of_a_tiktok_welcome_is_refused_and_stores_nothing(self):
        channel = self.channels['tiktok']
        channel._liwan_set_auto_message('welcome', {'body': 'Welcome'})
        self.switch_off(TIKTOK_FEATURE)
        self.login(self.manager)
        away = {'enabled': False, 'content': {'body': 'We are closed'}}
        for enabled, change in (
            (True, {'enabled': False}), (True, {'enabled': True, 'content': {'body': 'Another welcome'}}),
            (False, {'enabled': True}), (False, {'enabled': True, 'content': {'body': 'Welcome'}}),
        ):
            with self.subTest(enabled=enabled, change=change):
                self.env.cr.execute(
                    "UPDATE liwan_inbox_channel SET welcome_enabled = %s, tiktok_welcome_id = 'am-welcome' WHERE id = %s",
                    [enabled, channel.id],
                )
                self.env.invalidate_all()
                with patch.object(requests, 'request') as request:
                    response = self.api('PATCH', f'{BASE}/channels/{channel.id}/automation', {'welcome': change, 'away': away})
                self.assertNotIncluded(response, TIKTOK_FEATURE)
                request.assert_not_called()
                self.env.invalidate_all()
                self.assertEqual((channel.welcome_enabled, channel._liwan_auto_message('welcome').body), (enabled, 'Welcome'))
                self.assertFalse(channel._liwan_auto_message('away'))

    def test_a_sector_preset_fills_a_switched_off_welcome(self):
        channel = self.channels['tiktok']
        self.switch_off(TIKTOK_FEATURE)
        with patch.object(requests, 'request') as request:
            channel._liwan_fill_automation({'body': 'Welcome'}, None)
        request.assert_not_called()
        self.assertEqual(channel._liwan_auto_message('welcome').body, 'Welcome')
