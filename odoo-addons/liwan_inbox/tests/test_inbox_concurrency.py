# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two transactions on one snapshot: a keyword stays in one kind, and a TikTok channel stays within its item limit."""
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure, UniqueViolation

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import tiktok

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
