# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two transactions at once: keywords, TikTok item limits, a relay removal racing a new channel and a deletion racing a restore."""
import os
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import (
    LockNotAvailable,
    SerializationFailure,
    UniqueViolation,
)

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import tiktok
from odoo.addons.liwan_inbox.models import channel_tiktok

QUESTION = {'kind': 'question', 'question': 'Do you deliver?', 'answer': 'Yes, city-wide.'}


@tagged('post_install', '-at_install', 'liwan')
class TestInboxConcurrency(TransactionCase):

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        self.company_id = self.env.ref('base.main_company').id

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [self.company_id]})

    def test_a_stale_insert_cannot_list_a_keyword_in_the_other_kind(self):
        word = 'race' + uuid4().hex

        def keyword(cursor, kind, value):
            return self._env(cursor)['liwan.inbox.opt.keyword'].create({
                'company_id': self.company_id, 'kind': kind, 'value': value,
            })

        try:
            with self.registry.cursor() as stale:
                stale.execute('SELECT 1')  # Fix the snapshot before the first keyword commits.
                with self.registry.cursor() as first:
                    keyword(first, 'stop', word)
                    first.commit()
                with self.assertRaises(UniqueViolation), mute_logger('odoo.sql_db'):
                    keyword(stale, 'start', word.upper())
                stale.rollback()
        finally:
            with self.registry.cursor() as cleanup:
                rows = self._env(cleanup)['liwan.inbox.opt.keyword'].search([('normalized', '=', word)])
                self.assertEqual(rows.mapped('kind'), ['stop'])
                rows.unlink()
                cleanup.commit()

    def test_a_relay_removal_waits_for_a_channel_being_created_for_its_account(self):
        open_id = 'race-' + uuid4().hex
        with self.registry.cursor() as setup:
            env = self._env(setup)
            connection_id = env['liwan.integration.connection'].create({
                'company_id': self.company_id, 'provider': 'tiktok', 'external_id': open_id,
            }).id
            row_id = env['liwan.inbox.tiktok.unbind'].create({'open_id': open_id}).id
            setup.commit()
        relay = {'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_TIKTOK_RELAY_TOKEN': 'test-only-relay-token'}
        try:
            with patch.dict(os.environ, relay), patch.object(channel_tiktok.requests, 'request') as request:
                with self.registry.cursor() as creating:
                    env = self._env(creating)
                    with patch.object(type(env['liwan.entitlement.service']), 'require'):
                        env['liwan.inbox.channel'].create({
                            'name': 'TikTok race', 'kind': 'tiktok', 'state': 'connected', 'connection_id': connection_id,
                        })
                    with self.registry.cursor() as cron:
                        row = self._env(cron)['liwan.inbox.tiktok.unbind'].browse(row_id)
                        row._liwan_unbind([])
                        self.assertTrue(row.exists())
                    creating.commit()
                with self.registry.cursor() as cron:
                    row = self._env(cron)['liwan.inbox.tiktok.unbind'].browse(row_id)
                    row._liwan_unbind([])
                    self.assertFalse(row.exists())
                    cron.commit()
            request.assert_not_called()
        finally:
            with self.registry.cursor() as cleanup:
                env = self._env(cleanup)
                env['liwan.inbox.tiktok.unbind'].search([('open_id', '=', open_id)]).unlink()
                env['liwan.inbox.channel'].search([('connection_id', '=', connection_id)]).unlink()
                env['liwan.integration.connection'].browse(connection_id).unlink()
                cleanup.commit()

    def _channel(self):
        """A committed TikTok channel one item short of its suggested question limit."""
        with self.registry.cursor() as setup:
            env = self._env(setup)
            connection = env['liwan.integration.connection'].create({
                'company_id': self.company_id, 'provider': 'tiktok', 'external_id': 'race-' + uuid4().hex,
            })
            # The channel create asks for the Inbox feature; the committed fixture leaves the tenant profile as it is.
            with patch.object(type(env['liwan.entitlement.service']), 'require'):
                channel = env['liwan.inbox.channel'].create({
                    'name': 'TikTok race', 'kind': 'tiktok', 'state': 'connected', 'connection_id': connection.id,
                })
            env['liwan.inbox.tiktok.shortcut'].create([
                {'channel_id': channel.id, **QUESTION} for _number in range(tiktok.MAX_QUESTIONS - 1)
            ])
            fixture = channel.id, connection.id
            setup.commit()
        return fixture

    def test_a_deletion_waits_for_the_restore_the_cron_is_making(self):
        """Calling TikTok first would let the cron switch the message on again for a channel that is then gone."""
        channel_id, connection_id = self._channel()
        channels = type(self.env['liwan.inbox.channel'])
        with self.registry.cursor() as setup:
            env = self._env(setup)
            env['liwan.inbox.channel'].browse(channel_id).tiktok_prompts_enabled = True
            pause_id = env['liwan.inbox.tiktok.pause'].create({
                'channel_id': channel_id, 'auto_type': 'prompt', 'state': 'restoring',
            }).id
            setup.commit()
        with patch.object(channels, '_liwan_credentials'), patch.object(tiktok, 'set_auto_message_status') as status:
            try:
                with self.registry.cursor() as cron, self.registry.cursor() as deleting:
                    self.assertTrue(self._env(cron)['liwan.inbox.tiktok.pause'].browse(pause_id).try_lock_for_update())
                    deleting.execute("SET LOCAL lock_timeout = '300ms'")
                    with self.assertRaises(LockNotAvailable), mute_logger('odoo.sql_db'):
                        self._env(deleting)['liwan.inbox.channel'].browse(channel_id).unlink()
                    deleting.rollback()
                    status.assert_not_called()
            finally:
                with self.registry.cursor() as cleanup:
                    env = self._env(cleanup)
                    env['liwan.inbox.channel'].browse(channel_id).unlink()
                    env['liwan.integration.connection'].browse(connection_id).unlink()
                    cleanup.commit()

    def _question(self, cursor, channel_id):
        return self._env(cursor)['liwan.inbox.tiktok.shortcut'].create({'channel_id': channel_id, **QUESTION})

    def test_a_stale_item_is_run_again_and_meets_the_limit_the_first_reached(self):
        channel_id, connection_id = self._channel()
        try:
            with patch.object(tiktok, 'create_auto_message') as create:
                with self.registry.cursor() as stale:
                    stale.execute('SELECT 1')  # Fix the snapshot before the first item commits.
                    with self.registry.cursor() as first:
                        self._question(first, channel_id)
                        first.commit()
                    with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                        self._question(stale, channel_id)
                    stale.rollback()
                with self.registry.cursor() as retry:
                    with self.assertRaises(LiwanAccessRule) as refusal:
                        self._question(retry, channel_id)
                    self.assertEqual(refusal.exception.details, {'reason': 'inbox_tiktok_auto_message_limit'})
                    retry.rollback()
                self.assertEqual(create.call_count, 0, 'storing an item must not call TikTok')
            with self.registry.cursor() as check:
                shortcuts = self._env(check)['liwan.inbox.tiktok.shortcut'].search([('channel_id', '=', channel_id)])
                self.assertEqual(len(shortcuts), tiktok.MAX_QUESTIONS)
        finally:
            with self.registry.cursor() as cleanup:
                env = self._env(cleanup)
                env['liwan.inbox.tiktok.shortcut'].search([('channel_id', '=', channel_id)]).unlink()
                env['liwan.inbox.channel'].browse(channel_id).unlink()
                env['liwan.integration.connection'].browse(connection_id).unlink()
                cleanup.commit()
