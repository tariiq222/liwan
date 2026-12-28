# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime, timedelta

from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanQueueCase


@tagged('post_install', '-at_install', 'liwan')
class TestQueueConfigModels(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.Settings = self.env['liwan.queue.settings']
        self.Hours = self.env['liwan.queue.hours']

    def _service(self, **values):
        return self.env['liwan.queue.queue'].create({
            'name_ar': 'خدمة', 'name_en': 'Service', 'public_label': 'خدمة', 'prefix': 'C', **values,
        })

    def _assert_refused_by_database(self, operation):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            operation()
            self.env.flush_all()

    def test_prefix_is_unique_in_a_company_archived_included(self):
        self.queue_a.active = False
        self.env.flush_all()
        self._assert_refused_by_database(lambda: self._service(prefix='A'))

    def test_prefix_is_one_to_three_capital_letters(self):
        for prefix in ('a', 'ABCD', 'A1'):
            self._assert_refused_by_database(lambda: self._service(prefix=prefix))

    def test_default_point_word_is_window_and_a_service_inherits(self):
        self.assertEqual(self.point_1._liwan_destination(self.queue_a), {'ar': 'شباك 1', 'en': 'Window 1'})

    def test_a_service_word_overrides_the_branch(self):
        self.queue_a.point_word = 'clinic'
        self.assertEqual(self.point_1._liwan_destination(self.queue_a), {'ar': 'عيادة 1', 'en': 'Clinic 1'})

    def test_a_custom_branch_word_is_inherited(self):
        self.Settings.create({
            'default_point_word': 'custom', 'point_word_custom_ar': 'نافذة', 'point_word_custom_en': 'Booth',
        })
        self.assertEqual(self.point_2._liwan_destination(self.queue_b), {'ar': 'نافذة 2', 'en': 'Booth 2'})

    def test_custom_point_word_needs_both_languages(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.queue_a.write({'point_word': 'custom', 'point_word_custom_ar': 'نافذة'})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.Settings.create({'default_point_word': 'custom', 'point_word_custom_en': 'Booth'})

    def test_an_unknown_timezone_is_refused(self):
        # The last three are files of the time zone database that name no zone of a place.
        for zone in ('Mars/Olympus', 'Factory', 'localtime', 'posixrules'):
            with self.subTest(zone=zone), self.assertRaises(ValidationError), self.cr.savepoint():
                self.Settings.create({'timezone': zone})

    def test_no_hours_rows_means_always_open(self):
        self.assertTrue(self.Hours._liwan_issuing_open(self.queue_a))
        self.assertIsNone(self.Hours._liwan_closing_minute(self.queue_a))

    def test_service_hours_replace_branch_hours_for_that_service(self):
        # Monday 2026-01-05, 10:00 in Riyadh.
        now = datetime(2026, 1, 5, 7, 0)
        self.company.partner_id.tz = False
        self.Hours.create([
            {'weekday': 0, 'from_minute': 480, 'to_minute': 540},
            {'queue_id': self.queue_b.id, 'weekday': 0, 'from_minute': 540, 'to_minute': 720},
        ])
        self.assertFalse(self.Hours._liwan_issuing_open(self.queue_a, now))
        self.assertIsNotNone(self.Hours._liwan_closing_minute(self.queue_a, now))
        self.assertTrue(self.Hours._liwan_issuing_open(self.queue_b, now))
        self.assertIsNone(self.Hours._liwan_closing_minute(self.queue_b, now))

    def test_a_day_without_an_interval_is_closed_for_issuing(self):
        self.Hours.create({'weekday': 0, 'from_minute': 0, 'to_minute': 1440})
        tuesday = datetime(2026, 1, 6, 7, 0)
        self.assertFalse(self.Hours._liwan_issuing_open(self.queue_a, tuesday))
        self.assertIsNone(self.Hours._liwan_closing_minute(self.queue_a, tuesday))

    def test_hours_must_end_after_they_start(self):
        self._assert_refused_by_database(
            lambda: self.Hours.create({'weekday': 0, 'from_minute': 1200, 'to_minute': 120}),
        )

    def test_timezone_falls_back_to_the_company_partner_then_riyadh(self):
        self.company.partner_id.tz = False
        self.assertEqual(self.Settings._liwan_timezone(self.company), 'Asia/Riyadh')
        self.company.partner_id.tz = 'Asia/Dubai'
        self.assertEqual(self.Settings._liwan_timezone(self.company), 'Asia/Dubai')
        self.Settings.create({'timezone': 'Africa/Cairo'})
        self.assertEqual(self.Settings._liwan_timezone(self.company), 'Africa/Cairo')

    def test_today_is_the_branch_date_not_utc(self):
        self.company.partner_id.tz = False
        self.assertEqual(self.Settings._liwan_today(self.company, datetime(2026, 1, 1, 21, 30)), date(2026, 1, 2))

    def test_numbering_reset_change_applies_from_the_next_day(self):
        today = self.Settings._liwan_today(self.company)
        tomorrow = today + timedelta(days=1)
        settings = self.Settings.create({})
        settings.numbering_reset = 'never'
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, today), 'daily')
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, tomorrow), 'never')
        # Undone the same day: today's mode never changed, and tomorrow keeps it.
        settings.numbering_reset = 'daily'
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, today), 'daily')
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, tomorrow), 'daily')

    def test_numbering_reset_of_the_first_save_applies_from_the_next_day(self):
        today = self.Settings._liwan_today(self.company)
        self.Settings.create({'numbering_reset': 'never'})
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, today), 'daily')
        self.assertEqual(self.Settings._liwan_numbering_mode(self.company, today + timedelta(days=1)), 'never')

    def test_setting_out_of_range_is_refused(self):
        self._assert_refused_by_database(lambda: self.Settings.create({'recall_limit': 6}))
        self._assert_refused_by_database(lambda: self.queue_a.write({'booked_ratio': 11}))
        self._assert_refused_by_database(lambda: self.queue_a.write({'window_before_minutes': 121}))
