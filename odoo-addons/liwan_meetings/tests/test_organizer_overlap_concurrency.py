# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two overlapping meetings of one organizer scheduled on one snapshot: exactly one is committed."""
from datetime import datetime
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ConcurrencyError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

FIRST = (datetime(2031, 3, 4, 10, 0), datetime(2031, 3, 4, 11, 0))
CLASH = (datetime(2031, 3, 4, 10, 30), datetime(2031, 3, 4, 11, 30))


@tagged('post_install', '-at_install', 'liwan')
class TestOrganizerOverlapConcurrency(TransactionCase):

    def _organizer(self, with_guard):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        with self.registry.cursor() as setup:
            env = api.Environment(setup, SUPERUSER_ID, {})
            organizer = new_test_user(env, login='overlap_race_' + uuid4().hex, groups='liwan_core.group_employee')
            if with_guard:
                env['liwan.meeting.organizer.guard']._liwan_touch(organizer)
            fixture = organizer.id, organizer.partner_id.id
            setup.commit()
        return fixture

    def _cleanup(self, organizer_id, partner_id):
        with self.registry.cursor() as cleanup:
            env = api.Environment(cleanup, SUPERUSER_ID, {})
            env['liwan.meeting.minute'].search([('organizer_id', '=', organizer_id)]).unlink()
            env['res.users'].browse(organizer_id).unlink()
            env['res.partner'].browse(partner_id).unlink()
            cleanup.commit()

    def _schedule(self, cursor, organizer_id, slot):
        env = api.Environment(cursor, SUPERUSER_ID, {})
        return env['liwan.meeting.minute'].create({
            'name': 'Overlap race', 'organizer_id': organizer_id, 'meeting_date': slot[0].date(),
            'start_datetime': slot[0], 'end_datetime': slot[1],
        })

    def _assert_one_meeting_commits(self, with_guard, stale_error):
        organizer_id, partner_id = self._organizer(with_guard)
        try:
            with self.registry.cursor() as stale:
                stale.execute('SELECT 1')  # Fix the snapshot before the first meeting commits.
                with self.registry.cursor() as first:
                    self._schedule(first, organizer_id, FIRST)
                    first.commit()
                with self.assertRaises(stale_error), mute_logger('odoo.sql_db'):
                    self._schedule(stale, organizer_id, CLASH)
                stale.rollback()
            with self.registry.cursor() as retry:
                with self.assertRaises(ValidationError):
                    self._schedule(retry, organizer_id, CLASH)
                retry.rollback()
            with self.registry.cursor() as check:
                env = api.Environment(check, SUPERUSER_ID, {})
                meetings = env['liwan.meeting.minute'].search([('organizer_id', '=', organizer_id)])
                self.assertEqual(meetings.mapped('start_datetime'), [FIRST[0]])
        finally:
            self._cleanup(organizer_id, partner_id)

    def test_a_stale_overlap_fails_serialization_on_the_guard_row(self):
        self._assert_one_meeting_commits(with_guard=True, stale_error=SerializationFailure)

    def test_a_stale_overlap_meets_the_guard_row_the_first_schedule_created(self):
        self._assert_one_meeting_commits(with_guard=False, stale_error=ConcurrencyError)
