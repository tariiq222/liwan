# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The file of a received message is fetched by its own cron: no failed download, tenant state or full storage loses it."""
from datetime import timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import requests

from odoo import SUPERUSER_ID, api, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from . import whatsapp_payloads as wa
from .common import LiwanInboxCase
from odoo.addons.liwan_inbox.adapters import errors, whatsapp
from odoo.addons.liwan_inbox.models import batch, message_media_fetch
from odoo.addons.liwan_inbox.models.constants import (
    BACKOFF_MINUTES,
    MAX_ATTEMPTS,
    MEDIA_CRON,
)
from odoo.addons.liwan_inbox.models.message_media_fetch import (
    LiwanInboxMessageMediaFetch,
)
from odoo.addons.liwan_inbox.models.privacy_hooks import MESSAGE_CLEARED_VALUES
from odoo.addons.liwan_inbox.serializers.conversation import dump_messages
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MIB = 1048576
IMAGE = whatsapp.Media(content=b'jpeg-bytes', mimetype='image/jpeg')
PROVIDER_DOWN = errors.ProviderError('media download refused: HTTP 503', retryable=True)
PROVIDER_REFUSED = errors.ProviderError('media download refused: HTTP 404', retryable=False)


def fetch_when_due(env, message):
    """Run the media cron at the moment the file of `message` is due."""
    with patch('odoo.fields.Datetime.now', return_value=message.media_fetch_next_at or fields.Datetime.now()):
        env['liwan.inbox.message']._liwan_run_media_fetch()


def files_of(message):
    return message.env['ir.attachment'].search([('res_model', '=', 'liwan.inbox.message'), ('res_id', '=', message.id)])


def fill_storage(case):
    """A paid tenant that already stores more than its limit."""
    case.env['ir.attachment'].create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
    case.set_mode('saas')
    profile = case.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
    profile.write({'features': {**profile.features, 'storage.limit_mb': 1}})


def graph_answer(status, payload):
    answer = MagicMock(status_code=status)
    answer.json.return_value = payload
    return answer


@tagged('post_install', '-at_install', 'liwan')
class TestMediaFetch(LiwanInboxCase):

    def receive(self, payload=None, provider_id='wamid.IMG1'):
        self.store_event(self.channel, payload or wa.inbound_media())
        self.env['liwan.inbox.event']._liwan_run_events()
        return self.env['liwan.inbox.message'].search([('provider_message_id', '=', provider_id)])

    def fetch(self, message, *answers):
        """Run the cron when the file is due; `answers` are what the provider does. Returns the provider mock."""
        with patch.object(whatsapp, 'fetch_media', side_effect=answers) as provider:
            fetch_when_due(self.env, message)
        return provider

    def wakes_at(self, at):
        cron = self.env.ref(MEDIA_CRON)
        return bool(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id), ('call_at', '=', at)]))

    def assertStored(self, message, name='image'):
        self.assertEqual(files_of(message).mapped(lambda file: (file.name, file.raw, file.mimetype)), [(name, b'jpeg-bytes', 'image/jpeg')])
        self.assertEqual(
            (message.media_filename, message.media_mimetype, message.media_fetch_attempts, message.media_fetch_next_at, message.error),
            (False, False, 0, False, False),
        )

    def media_failed(self, message):
        return dump_messages(message)[0]['media_failed']

    def admin_user(self, login):
        user = new_test_user(self.env, login=login, name=login, groups='liwan_core.group_employee')
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.env.company.id},
        ])
        return user

    def test_the_event_stores_the_message_at_once_and_leaves_the_file_to_the_cron(self):
        with patch.object(whatsapp, 'fetch_media') as provider:
            message = self.receive()
        provider.assert_not_called()
        self.assertEqual((message.body, message.media_id, message.error), ('[image]', 'media-1', False))
        self.assertTrue(message.conversation_id.unread)
        self.assertTrue(message.media_fetch_next_at)
        self.assertTrue(self.wakes_at(message.media_fetch_next_at))

    def test_a_provider_outage_then_an_answer_stores_the_file(self):
        message = self.receive()
        due = message.media_fetch_next_at
        self.fetch(message, PROVIDER_DOWN)
        retry_at = due + timedelta(minutes=BACKOFF_MINUTES[0])
        self.assertEqual((message.media_fetch_attempts, message.media_fetch_next_at), (1, retry_at))
        self.assertTrue(self.wakes_at(retry_at))
        self.assertFalse(message.error or self.media_failed(message))
        with patch.object(whatsapp, 'fetch_media') as provider:
            self.env['liwan.inbox.message']._liwan_run_media_fetch()
        provider.assert_not_called()
        self.fetch(message, IMAGE)
        self.assertStored(message)

    def test_the_failure_shows_only_after_the_last_attempt(self):
        message = self.receive()
        for attempt in range(1, MAX_ATTEMPTS):
            self.fetch(message, PROVIDER_DOWN)
            self.assertEqual((message.media_fetch_attempts, self.media_failed(message)), (attempt, False))
        self.fetch(message, PROVIDER_DOWN)
        self.assertEqual((message.error, self.media_failed(message)), (str(PROVIDER_DOWN), True))
        self.assertFalse(message.media_fetch_next_at)
        self.assertEqual(self.fetch(message, IMAGE).call_count, 0)

    def test_a_refusal_of_the_provider_is_final(self):
        message = self.receive()
        self.fetch(message, PROVIDER_REFUSED)
        self.assertEqual((message.error, message.media_fetch_next_at), (str(PROVIDER_REFUSED), False))
        self.assertFalse(files_of(message))

    def test_the_end_of_a_fetch_refreshes_the_open_threads(self):
        for answer, notified in ((PROVIDER_DOWN, 0), (IMAGE, 1)):
            message = self.receive()
            with patch.object(type(message.conversation_id), '_liwan_notify_bus') as notify:
                self.fetch(message, answer)
            self.assertEqual(notify.call_count, notified)
        refused = self.receive(wa.inbound_media('wamid.IMG2'), 'wamid.IMG2')
        with patch.object(type(refused.conversation_id), '_liwan_notify_bus') as notify:
            self.fetch(refused, PROVIDER_REFUSED)
        self.assertEqual(notify.call_count, 1)

    def test_a_tenant_above_its_storage_limit_stores_the_file_and_its_usage_rises(self):
        fill_storage(self)
        service = self.env['liwan.entitlement.service']
        used = service._liwan_storage_used()
        message = self.receive()
        self.fetch(message, IMAGE)
        self.assertStored(message)
        self.assertEqual(service._liwan_storage_used(), used + len(IMAGE.content))

    def test_a_redelivery_creates_no_second_message_and_no_second_file(self):
        message = self.receive()
        self.fetch(message, PROVIDER_DOWN)
        waiting = message.media_fetch_next_at
        self.assertEqual(self.receive(wa.inbound_media(caption='Again')), message)
        self.assertEqual((message.media_fetch_attempts, message.media_fetch_next_at), (1, waiting))
        self.fetch(message, IMAGE)
        self.assertEqual(self.receive(wa.inbound_media(caption='Once more')), message)
        self.assertEqual(self.fetch(message, IMAGE).call_count, 0)
        self.assertStored(message)

    def test_a_document_keeps_its_file_name_across_a_retry(self):
        message = self.receive(wa.inbound_message(
            'document', {'id': 'media-2', 'mime_type': 'application/pdf', 'filename': 'contract.pdf'}, 'wamid.DOC1',
        ), 'wamid.DOC1')
        self.fetch(message, PROVIDER_DOWN)
        self.fetch(message, IMAGE)
        self.assertStored(message, name='contract.pdf')

    def test_a_storage_warning_that_fails_costs_one_attempt_and_not_the_file(self):
        fill_storage(self)
        message = self.receive()
        warn = patch.object(type(self.env['liwan.notify.storage.limit']), '_liwan_warn', side_effect=AccessError('no'))
        with warn as warned, mute_logger('odoo.addons.liwan_inbox.models.batch'):
            self.fetch(message, IMAGE)
        self.assertEqual((warned.call_count, message.media_fetch_attempts, message.error), (1, 1, False))
        self.assertFalse(files_of(message))
        self.fetch(message, IMAGE)
        self.assertStored(message)

    def test_the_storage_warning_reaches_a_read_only_administrator_and_the_file_is_stored(self):
        # The second one keeps the full access every tenant must have.
        admins = self.env['res.users'].union(*(self.admin_user(login) for login in ('media_admin', 'media_admin_full')))
        fill_storage(self)
        admins[0].write({'liwan_read_only': True, 'liwan_seat_choice': 'customer'})
        message = self.receive()
        self.fetch(message, IMAGE)
        self.assertStored(message)
        warned = self.env['mail.message'].search([('liwan_notification_kind', '=', 'storage.limit_warning')]).partner_ids
        self.assertLessEqual(admins.partner_id, warned)

    def test_an_unexpected_error_names_only_its_type(self):
        message = self.receive()
        with mute_logger('odoo.addons.liwan_inbox.models.batch'):
            for _attempt in range(MAX_ATTEMPTS):
                self.fetch(message, RuntimeError('a provider secret'))
        self.assertEqual((message.error, message.media_fetch_next_at), ('unexpected error: RuntimeError', False))

    def test_a_deleted_message_does_not_stop_the_batch(self):
        gone = self.receive()
        kept = self.receive(wa.inbound_media('wamid.IMG2'), 'wamid.IMG2')

        def delete_first(*_args):
            gone.unlink()
            return IMAGE

        kept.media_fetch_next_at -= timedelta(minutes=1)  # the older one runs first, and deletes the other
        with patch.object(whatsapp, 'fetch_media', side_effect=delete_first) as provider:
            self.env['liwan.inbox.message']._liwan_run_media_fetch()
        self.assertEqual(provider.call_count, 1)
        self.assertStored(kept)

    def test_a_run_takes_the_newest_message_first_batch_after_batch(self):
        older, newer = (
            self.receive(wa.inbound_media(provider_id, media_id=provider_id), provider_id) for provider_id in ('wamid.A', 'wamid.B')
        )
        older.date -= timedelta(days=30)  # an imported one, queued before the live message
        older.media_fetch_next_at -= timedelta(minutes=5)
        with patch.object(message_media_fetch, 'MEDIA_BATCH', 1), patch.object(whatsapp, 'fetch_media', return_value=IMAGE) as provider:
            self.env['liwan.inbox.message']._liwan_run_media_fetch()
        self.assertEqual([call.args[1] for call in provider.call_args_list], ['wamid.B', 'wamid.A'])
        self.assertEqual((len(files_of(older)), len(files_of(newer))), (1, 1))

    def test_a_lookup_the_provider_does_not_answer_is_tried_again(self):
        message = self.receive()
        with patch.object(requests, 'request', side_effect=requests.ReadTimeout('too late')):
            fetch_when_due(self.env, message)
        self.assertEqual((message.media_fetch_attempts, message.error), (1, False))
        self.fetch(message, IMAGE)
        self.assertStored(message)

    def provider_with_a_refused_token(self, calls):
        """Meta refuses the token for every media id but `media-ok`, whose file is served."""
        def graph(_method, url, **_kwargs):
            calls.append(url.rsplit('/', 1)[1])
            if calls[-1] == 'media-ok':
                return graph_answer(200, {'url': 'https://lookaside.fbsbx.com/x', 'mime_type': 'image/jpeg'})
            return graph_answer(401, {'error': {'code': 190, 'message': 'Error validating access token'}})

        stream = MagicMock(status_code=200, headers={}, **{'iter_content.return_value': [IMAGE.content]})
        return patch.multiple(requests, request=MagicMock(side_effect=graph), get=MagicMock(return_value=stream))

    def test_files_wait_while_the_account_refuses_the_token_and_arrive_after_the_reconnection(self):
        other = self.make_channel(phone_id='700000000001', business_account_id='200000000002')
        waiting = [self.receive(wa.inbound_media(provider_id), provider_id) for provider_id in ('wamid.A', 'wamid.B')]
        served = self.env['liwan.inbox.message'].create({
            'conversation_id': self.make_conversation(channel=other).id, 'direction': 'in', 'kind': 'image', 'body': '[image]',
            'delivery_state': 'received', 'provider_message_id': 'wamid.OK', 'date': waiting[0].date - timedelta(days=1),
        })
        served._liwan_expect_media('media-ok')
        for _run in range(2):
            calls = []
            with (
                self.provider_with_a_refused_token(calls), patch.object(message_media_fetch, 'MEDIA_BATCH', 1),
                patch.object(LiwanInboxMessageMediaFetch, '_liwan_wake_media') as wake,
            ):
                self.env['liwan.inbox.message']._liwan_run_media_fetch()
            self.assertEqual(calls.count('media-1'), 1)  # one question for the channel, whatever waits behind it
            wake.assert_not_called()
            self.assertStored(served)
            for message in waiting:
                self.assertEqual((message.media_fetch_attempts, bool(message.media_fetch_next_at), message.error), (0, True, False))
        with patch.object(LiwanInboxMessageMediaFetch, '_liwan_wake_media') as wake:
            self.channel.write({'state': 'connected'})
        wake.assert_called_once_with()
        with patch.object(whatsapp, 'fetch_media', return_value=IMAGE):
            self.env['liwan.inbox.message']._liwan_run_media_fetch()
        for message in waiting:
            self.assertStored(message)

    def test_files_wait_while_the_connection_is_disabled_or_holds_no_token(self):
        message = self.receive()
        connection = self.channel.connection_id
        connection.state = 'disabled'
        self.assertEqual(self.fetch(message, IMAGE).call_count, 0)
        connection.state = 'connected'
        token = connection.secret_ids.filtered(lambda secret: secret.name == 'access_token')
        token.unlink()
        self.assertEqual(self.fetch(message, IMAGE).call_count, 0)
        self.assertEqual((message.media_fetch_attempts, bool(message.media_fetch_next_at), message.error), (0, True, False))
        connection._liwan_store_secrets({'access_token': 'token-2'})
        self.fetch(message, IMAGE)
        self.assertStored(message)

    def test_an_idle_run_is_one_search_on_the_waiting_index(self):
        Message = self.env['liwan.inbox.message']
        Message._liwan_run_media_fetch()  # the tenant policy is read once and cached
        self.env.flush_all()
        with self.assertQueryCount(1):
            Message._liwan_run_media_fetch()
        self.env.cr.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'liwan_inbox_message__media_fetch_next_at_index'")
        self.assertIn('WHERE (media_fetch_next_at IS NOT NULL)', self.env.cr.fetchone()[0])


@tagged('post_install', '-at_install', 'liwan')
class TestMediaFetchConcurrency(TransactionCase):
    """The message of a file is written by another transaction while the file downloads."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        self.company_id = self.env.ref('base.main_company').id
        # No worker runs the cron, and a committed wake-up would outlive the test.
        self.wake = self.startPatcher(patch.object(type(self.env['ir.cron']), '_trigger'))
        service = self.env['liwan.entitlement.service']
        features = service._liwan_legacy_features_for(self.env['liwan.feature.registry']._liwan_installed_module_ids())
        self.startPatcher(patch.object(type(service), '_liwan_features_payload', lambda model, profile=None: features))
        self.message_id = self._waiting_message()
        self.addCleanup(self._remove_fixture)

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [self.company_id]})

    def _waiting_message(self):
        number = str(uuid4().int)[:12]
        with self.registry.cursor() as setup:
            env = self._env(setup)
            company = {'company_id': self.company_id}
            connection = env['liwan.integration.connection'].create({
                **company, 'provider': 'meta', 'external_id': number, 'state': 'connected',
            })
            channel = env['liwan.inbox.channel'].create({
                'name': 'Media race', 'phone_number_id': number, 'state': 'connected', 'connection_id': connection.id,
            })
            contact = env['liwan.inbox.contact'].create({**company, 'name': 'Race'})
            identity = env['liwan.inbox.contact.identity'].create({
                **company, 'contact_id': contact.id, 'channel_kind': 'whatsapp', 'address': number,
            })
            conversation = env['liwan.inbox.conversation'].create({
                **company, 'channel_id': channel.id, 'contact_id': contact.id, 'identity_id': identity.id,
            })
            message = env['liwan.inbox.message'].create({
                **company, 'conversation_id': conversation.id, 'direction': 'in', 'kind': 'image', 'body': '[image]',
                'delivery_state': 'received', 'provider_message_id': 'wamid.' + number,
            })
            message._liwan_expect_media('media-1')
            message_id = message.id
            setup.commit()
        return message_id

    def _remove_fixture(self):
        with self.registry.cursor() as cleanup:
            conversation = self._env(cleanup)['liwan.inbox.message'].browse(self.message_id).conversation_id
            channel, contact = conversation.channel_id, conversation.contact_id
            connection = channel.connection_id
            conversation.unlink()
            contact.unlink()
            channel.unlink()
            connection.unlink()
            cleanup.commit()

    def write_elsewhere(self, values):
        with self.registry.cursor() as writer:
            self._env(writer)['liwan.inbox.message'].browse(self.message_id).write(values)
            writer.commit()

    def run_while_written(self, values=None):
        """One cron run in its own transaction; `values` are committed on the message by another one during the download.
        Returns the number of downloads."""
        downloads = []

        def ask(_message):
            downloads.append(1)
            if values:
                self.write_elsewhere(values)
            return IMAGE

        with (
            self.registry.cursor() as cron, patch.object(LiwanInboxMessageMediaFetch, '_liwan_ask_provider', ask),
            patch.object(batch, 'CONFLICT_WAIT_SECONDS', 0), mute_logger('odoo.sql_db', 'odoo.addons.liwan_inbox.models.batch'),
        ):
            self._env(cron)['liwan.inbox.message']._liwan_run_media_fetch()
        return len(downloads)

    def stored(self):
        with self.registry.cursor() as check:
            message = self._env(check)['liwan.inbox.message'].browse(self.message_id)
            return len(files_of(message)), message.media_fetch_attempts, bool(message.media_fetch_next_at), message.error

    def test_a_message_read_during_the_download_gets_that_file_in_the_same_run(self):
        self.wake.reset_mock()
        self.assertEqual(self.run_while_written({'read_receipt': 'pending'}), 1)
        self.assertEqual(self.stored(), (1, 0, False, False))
        self.wake.assert_not_called()

    def test_a_message_erased_during_the_download_never_gets_its_file(self):
        self.assertEqual(self.run_while_written(MESSAGE_CLEARED_VALUES), 1)
        self.assertEqual(self.run_while_written(), 0)
        self.assertEqual(self.stored(), (0, 0, False, False))

    def test_a_store_that_keeps_losing_counts_no_attempt_and_asks_for_another_run_at_once(self):
        store, stores = LiwanInboxMessageMediaFetch._liwan_store_media, []

        def lose(message, media):
            stores.append(1)
            self.write_elsewhere({'customer_reaction': str(len(stores))})
            store(message, media)

        self.wake.reset_mock()
        with patch.object(LiwanInboxMessageMediaFetch, '_liwan_store_media', lose):
            self.assertEqual(self.run_while_written(), 1)
        self.assertEqual(len(stores), 1 + batch.CONFLICT_REPLAYS)
        self.assertEqual(self.stored(), (0, 0, True, False))
        self.wake.assert_called_once_with(None)
        self.run_while_written()
        self.assertEqual(self.stored(), (1, 0, False, False))
