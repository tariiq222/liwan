# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import SUPERUSER_ID, api
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .automation_common import RULE_BODY
from .common import CHANNEL_KEYS, LiwanInboxCase
from odoo.addons.liwan_inbox.adapters import twilio_sender, whatsapp
from odoo.addons.liwan_inbox.serializers.settings import dump_channel_work
from odoo.addons.liwan_integrations_sa.serializers.connection import dump_connection

CHANNELS = '/api/v1/inbox/channels'
SID = 'AC' + 'a' * 32
TOKEN = 'twilio-auth-token-0123456789'
NUMBER = '+966501234567'
META_PHONE = '180000000001'
FIND_SENDER = twilio_sender.find_sender


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioChannel(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twilio = cls.env['liwan.integration.connection'].create({
            'provider': 'twilio', 'external_id': SID, 'state': 'connected',
        })
        cls.twilio._liwan_store_secrets({'auth_token': TOKEN})
        cls.meta = cls.channel.connection_id

    def setUp(self):
        super().setUp()
        sender_patch = patch.object(twilio_sender, 'find_sender', return_value={
            'sid': 'XE' + 'c' * 32, 'sender_id': f'whatsapp:{NUMBER}', 'status': 'ONLINE',
            'webhook': {'callback_url': 'https://liwan.test/api/v1/inbox/hooks/whatsapp', 'callback_method': 'POST'},
        })
        self.sender = sender_patch.start()
        self.addCleanup(sender_patch.stop)
        detail_patch = patch.object(twilio_sender, 'read_sender', side_effect=lambda access, sender: sender)
        detail_patch.start()
        self.addCleanup(detail_patch.stop)
        self.login(self.manager)

    def create_twilio(self, **fields):
        return self.api('POST', CHANNELS, {
            'name': 'Twilio sender', 'kind': 'whatsapp', 'connection_id': self.twilio.id,
            'phone_number_id': NUMBER, **fields,
        })

    def test_account_picker_and_mixed_work_list_keep_the_existing_meta_shape(self):
        accounts = self.get(f'{CHANNELS}/accounts?kind=whatsapp').json()['items']
        self.assertEqual({(row['id'], row['provider']) for row in accounts}, {(self.meta.id, 'meta'), (self.twilio.id, 'twilio')})
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn(TOKEN, response.text)
        body = response.json()
        self.assertEqual(body['twilio_webhook_url'], 'https://liwan.test/api/v1/inbox/hooks/whatsapp')
        self.assertEqual(set(body), CHANNEL_KEYS | {'meta_connection', 'meta_phone_number_id', 'twilio_webhook_url'})
        self.assertEqual((body['connection']['provider'], body['phone_number_id'], body['state']), ('twilio', NUMBER, 'draft'))
        channel = self.env['liwan.inbox.channel'].browse(body['id'])
        self.assertEqual(channel._liwan_twilio_access()['auth_token'], TOKEN)
        self.assertEqual(set(dump_channel_work(self.channel)), {'id', 'company_id', 'name', 'kind', 'team'})
        self.assertFalse(dump_channel_work(channel)['has_meta'])

    def test_connection_advertises_the_whatsapp_webhook(self):
        body = dump_connection(self.twilio, lambda: 'https://liwan.test')
        self.assertEqual(body['webhooks'], [
            {'use': 'inbox.twilio', 'url': 'https://liwan.test/api/v1/inbox/hooks/whatsapp'},
        ])

    def test_agents_see_twilio_work_references_without_access_to_its_secret(self):
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        channel = self.env['liwan.inbox.channel'].browse(response.json()['id'])
        self.login(self.agent)
        result = self.get(f'{CHANNELS}/work')
        self.assertEqual(result.status_code, 200, result.text)
        work_channels = {item['id']: item for item in result.json()['items']}
        self.assertEqual(work_channels[channel.id]['provider'], 'twilio')
        self.assertNotIn(TOKEN, result.text)
        with self.assertRaises(AccessError):
            channel.with_user(self.agent)._liwan_twilio_access()

    def test_destination_format_and_account_membership(self):
        for number in ('966501234567', '+066501234567', '+966 501234567', '+1'):
            self.assertError(self.create_twilio(phone_number_id=number), 422, 'invalid')
        self.assertError(self.create_twilio(provider='twilio'), 422, 'invalid')
        self.sender.return_value = None
        self.assertError(self.create_twilio(), 422, 'invalid')
        self.assertEqual(self.sender.call_args.args[0]['external_id'], SID)

    def test_complementary_meta_needs_a_matched_number_and_can_be_detached(self):
        values = {'meta_connection_id': self.meta.id, 'meta_phone_number_id': META_PHONE}
        self.assertError(self.create_twilio(meta_connection_id=self.meta.id), 422, 'invalid')
        with patch.object(whatsapp, 'account_phone_number', return_value='+966501234568'):
            self.assertError(self.create_twilio(**values), 422, 'invalid')
        with patch.object(whatsapp, 'account_phone_number', return_value=NUMBER):
            duplicate = self.create_twilio(**{**values, 'meta_phone_number_id': self.channel.phone_number_id})
            self.assertError(duplicate, 422, 'invalid')
            response = self.create_twilio(**values)
        self.assertEqual(response.status_code, 200, response.text)
        channel = self.env['liwan.inbox.channel'].browse(response.json()['id'])
        self.assertEqual(channel._liwan_credentials().phone_number_id, META_PHONE)
        self.assertTrue(dump_channel_work(channel)['has_meta'])
        response = self.api('PATCH', f'{CHANNELS}/{channel.id}', {'meta_connection_id': None, 'meta_phone_number_id': None})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()['meta_connection'])
        self.assertFalse(dump_channel_work(channel)['has_meta'])

    def test_disabled_direct_meta_can_share_its_history_with_a_new_twilio_channel(self):
        old_channel = self.channel
        conversation = self.make_conversation(channel=old_channel)
        old_channel.state = 'disabled'
        with patch.object(whatsapp, 'account_phone_number', return_value=NUMBER):
            response = self.create_twilio(meta_connection_id=self.meta.id, meta_phone_number_id=old_channel.phone_number_id)
        self.assertEqual(response.status_code, 200, response.text)
        twilio_id = response.json()['id']
        self.assertEqual(self.api('POST', f'{CHANNELS}/{twilio_id}/test', {}).json()['state'], 'connected')
        health = twilio_sender.sender_health({}, NUMBER)
        with patch.object(whatsapp, 'fetch_phone_health', return_value=health):
            refused = self.api('POST', f'{CHANNELS}/{old_channel.id}/test', {})
        self.assertError(refused, 422, 'invalid')
        self.assertEqual(old_channel.state, 'disabled')
        self.assertEqual(conversation.channel_id, old_channel)

    def test_twilio_automation_validates_provider_content_before_saving(self):
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        channel_id = response.json()['id']
        path = f'{CHANNELS}/{channel_id}/automation'
        interactive = {
            'type': 'buttons', 'body': 'Choose', 'header': 'Unsupported', 'footer': None,
            'buttons': [{'id': 'one', 'title': 'One'}],
        }
        for purpose, content in (
            ('welcome', {'body': 'a' * 1601}), ('away', {'interactive': interactive}),
        ):
            rejected = self.api('PATCH', path, {purpose: {'enabled': True, 'content': content}})
            self.assertError(rejected, 422, 'invalid')
        before = self.get(path).json()
        self.assertIsNone(before['welcome']['content'])
        self.assertIsNone(before['away']['content'])
        self.assertEqual(before['provider'], 'twilio')
        disabled = self.api('PATCH', path, {'away': {'enabled': False, 'content': {'interactive': interactive}}})
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertError(self.api('PATCH', path, {'away': {'enabled': True}}), 422, 'invalid')
        accepted = self.api('PATCH', path, {
            'welcome': {'enabled': True, 'content': {'body': 'a' * 1600}},
            'csat': {'enabled': True, 'question': 'a' * 1024, 'good': 'a' * 20},
        })
        self.assertEqual(accepted.status_code, 200, accepted.text)
        meta = self.api('PATCH', f'{CHANNELS}/{self.channel.id}/automation', {
            'welcome': {'enabled': True, 'content': {'body': 'a' * 1601}},
            'away': {'enabled': True, 'content': {'interactive': interactive}},
        })
        self.assertEqual(meta.status_code, 200, meta.text)

    def test_a_reply_saved_before_a_twilio_channel_exists_reports_its_failure(self):
        reply = self.api('POST', '/api/v1/inbox/rules', {
            **RULE_BODY, 'channel_id': None, 'reply': {'body': 'a' * 1601},
        })
        # The account fixture already exists, but the company has no Twilio channel yet.
        self.assertEqual(reply.status_code, 201, reply.text)
        result = self.create_twilio()
        self.assertEqual(result.status_code, 200, result.text)
        channel = self.env['liwan.inbox.channel'].browse(result.json()['id'])
        self.assertEqual(self.api('POST', f'{CHANNELS}/{channel.id}/test', {}).json()['state'], 'connected')
        conversation = self.make_conversation(channel=channel)
        rule = self.env['liwan.inbox.rule'].browse(reply.json()['id'])
        Automation = self.env['liwan.inbox.automation']
        message = conversation.message_ids.filtered(lambda row: row.direction == 'in')
        self.assertFalse(Automation._liwan_send(conversation, message, rule.reply_ids, 'Replied'))
        notes = conversation.message_ids.filtered(lambda message: message.direction == 'note')
        self.assertTrue(any('1600' in note.body for note in notes))
        self.assertFalse(conversation.message_ids.filtered(lambda message: message.direction == 'out'))

    def test_rules_validate_replies_in_their_current_and_new_twilio_scope(self):
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        channel_id = response.json()['id']
        rules = '/api/v1/inbox/rules'
        incompatible = {'body': 'a' * 1601}
        meta = self.api('POST', rules, {**RULE_BODY, 'channel_id': self.channel.id, 'reply': incompatible})
        self.assertEqual(meta.status_code, 201, meta.text)
        path = f'{rules}/{meta.json()["id"]}'
        for scope in (None, channel_id):
            self.assertError(self.api('POST', rules, {**RULE_BODY, 'channel_id': scope, 'reply': incompatible}), 422, 'invalid')
            self.assertError(self.api('PATCH', path, {'channel_id': scope}), 422, 'invalid')
        self.assertEqual(self.get(path).json()['channel']['id'], self.channel.id)
        disable = self.api('PATCH', path, {'channel_id': channel_id, 'active': False})
        self.assertEqual(disable.status_code, 200, disable.text)
        self.assertError(self.api('PATCH', path, {'active': True}), 422, 'invalid')
        fixed = self.api('PATCH', path, {'active': True, 'reply': {'body': 'Hello'}})
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual(fixed.json()['channel']['id'], channel_id)

    def test_another_company_cannot_activate_the_same_confirmed_number_twice(self):
        company = self.env['res.company'].create({'name': 'Separate WhatsApp company'})
        meta = self.make_channel(
            phone_id=META_PHONE, business_account_id='480000000001', owner_company_id=company.id,
            display_phone_number='+966 (50) 123-4567',
        )
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        channel = self.env['liwan.inbox.channel'].browse(response.json()['id'])
        url = f'{CHANNELS}/{channel.id}/test'
        refused = self.api('POST', url, {})
        self.assertError(refused, 422, 'invalid')
        self.assertEqual((meta.state, channel.state), ('connected', 'draft'))
        self.assertFalse(channel.meta_connection_id)

        meta.state = 'disabled'
        accepted = self.api('POST', url, {})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()['state'], 'connected')

    def test_an_unknown_or_placeholder_meta_number_does_not_reserve_a_sender(self):
        self.channel.display_phone_number = '966'
        sibling = self.make_channel(phone_id=META_PHONE, display_phone_number='966')
        self.assertEqual((self.channel.state, sibling.state), ('connected', 'connected'))
        response = self.create_twilio()
        self.assertEqual(response.status_code, 200, response.text)
        url = f'{CHANNELS}/{response.json()["id"]}/test'
        self.assertEqual(self.api('POST', url, {}).json()['state'], 'connected')

    def test_connection_test_checks_sender_and_a_failed_retest_does_not_enable_it(self):
        response = self.create_twilio()
        channel_id = response.json()['id']
        url = f'{CHANNELS}/{channel_id}'
        self.sender.return_value = {
            **self.sender.return_value, 'status': 'ONLINE', 'profile': {'name': 'Sender name'},
            'properties': {'quality_rating': 'HIGH', 'messaging_limit': '10K Customers/24hr'},
        }
        healthy = self.api('POST', f'{url}/test', {}).json()
        self.assertEqual(healthy['state'], 'connected')
        self.assertEqual(
            (healthy['health']['verified_name'], healthy['health']['quality_rating'], healthy['health']['messaging_limit']),
            ('Sender name', 'green', 'tier_10k'),
        )
        self.sender.return_value['properties'] = {'quality_rating': 'MEDIUM', 'messaging_limit': '2K Customers/24hr'}
        self.assertEqual(self.api('POST', f'{url}/test', {}).status_code, 200)
        alerts = self.get(f'{url}/alerts').json()['items']
        self.assertEqual({alert['kind'] for alert in alerts}, {'quality_changed', 'messaging_limit_changed'})
        self.assertEqual(self.api('PATCH', url, {'state': 'disabled'}).json()['state'], 'disabled')
        self.sender.return_value = {'status': 'OFFLINE'}
        result = self.api('POST', f'{url}/test', {})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['state'], 'disabled')

    def test_sender_probe_uses_the_account_and_sender_api_v2(self):
        sender = {'sender_id': f'whatsapp:{NUMBER}', 'sid': 'XE' + 'c' * 32, 'status': 'ONLINE'}
        access = {'external_id': SID, 'auth_token': TOKEN}
        with patch.object(twilio_sender, 'call', return_value={'senders': [sender], 'meta': {'next_page_url': None}}) as call:
            self.assertEqual(FIND_SENDER(access, NUMBER), sender)
        call.assert_called_once_with(
            'GET', twilio_sender.SENDERS_URL, access, SID, allow_redirects=False,
            params={'Channel': 'whatsapp', 'PageSize': 100},
        )
        health = twilio_sender.sender_health({'properties': {'quality_rating': [], 'messaging_limit': 'unrecognised'}}, NUMBER)
        self.assertEqual((health.quality_rating, health.messaging_limit), ('unknown', 'unknown'))
        unlimited = twilio_sender.sender_health({'properties': {'messaging_limit': 'Unlimited'}}, NUMBER)
        self.assertEqual(unlimited.messaging_limit, 'unlimited')


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioChannelConcurrency(TransactionCase):

    def test_a_stale_snapshot_cannot_activate_a_second_provider_for_the_number(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        company_id = self.env.ref('base.main_company').id

        def env_for(cursor):
            return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})

        def channels_in(cursor):
            return env_for(cursor)['liwan.inbox.channel']

        token = uuid4().hex
        digits = f'{int(token, 16) % 10**11:011d}'
        number = f'966{digits}'
        with self.registry.cursor() as setup:
            env = env_for(setup)
            providers = env['liwan.integration.connection'].create([
                {'provider': 'meta', 'external_id': f'99{digits}', 'state': 'connected'},
                {'provider': 'twilio', 'external_id': f'AC{token}', 'state': 'connected'},
            ])
            Channel = channels_in(setup)
            entitlement = type(env['liwan.entitlement.service'])
            with (
                patch.object(entitlement, 'require'),
                patch.object(entitlement, '_liwan_claim_channels'),
                patch.object(type(Channel), '_liwan_validate_provider_destination'),
            ):
                ids = Channel.create([
                    {'name': 'Meta activation race', 'connection_id': providers[0].id, 'phone_number_id': f'98{digits}',
                     'display_phone_number': f'+966 {digits}'},
                    {'name': 'Twilio activation race', 'connection_id': providers[1].id, 'phone_number_id': f'+{number}'},
                ]).ids
            provider_ids = providers.ids
            setup.commit()
        try:
            with self.registry.cursor() as stale:
                self.assertEqual(channels_in(stale).browse(ids).mapped('state'), ['draft', 'draft'])
                with self.registry.cursor() as first:
                    channels_in(first).browse(ids[0]).state = 'connected'
                    first.commit()
                with self.assertRaises(UniqueViolation) as collision, mute_logger('odoo.sql_db'), stale.savepoint():
                    next_channel = channels_in(stale).browse(ids[1])
                    next_channel.state = 'connected'
                    next_channel.flush_recordset(['state'])
                self.assertEqual(collision.exception.diag.constraint_name, 'liwan_inbox_channel_confirmed_number_unique')
                stale.rollback()
        finally:
            with self.registry.cursor() as cleanup:
                env = env_for(cleanup)
                with patch.object(type(env['liwan.entitlement.service']), '_liwan_claim_channels'):
                    channels_in(cleanup).browse(ids).unlink()
                env['liwan.integration.connection'].browse(provider_ids).unlink()
                cleanup.commit()
