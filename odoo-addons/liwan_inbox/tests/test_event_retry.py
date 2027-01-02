# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from . import whatsapp_payloads as wa
from .common import LiwanInboxCase
from odoo.addons.liwan_inbox.models.constants import (
    BACKOFF_MINUTES,
    EVENT_CRON,
    MAX_ATTEMPTS,
)

BROKEN_PAYLOAD = '{"entry": "x"'


def run_when_due(env, event):
    """Run the event cron at the moment the failed `event` is due again."""
    with patch('odoo.fields.Datetime.now', return_value=event.next_attempt_at or fields.Datetime.now()):
        env['liwan.inbox.event']._liwan_run_events()


@tagged('post_install', '-at_install', 'liwan')
class TestEventRetry(LiwanInboxCase):

    def broken_event(self):
        event = self.store_event(self.channel, BROKEN_PAYLOAD)
        self.env['liwan.inbox.event']._liwan_run_events()
        return event

    def test_a_failed_event_waits_before_its_next_attempt(self):
        event = self.broken_event()
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((event.state, event.attempts), ('failed', 1))
        run_when_due(self.env, event)
        self.assertEqual((event.state, event.attempts), ('failed', 2))

    def test_each_failure_wakes_the_cron_when_the_event_is_due_and_the_last_one_does_not_wait(self):
        event = self.store_event(self.channel, BROKEN_PAYLOAD)
        cron = self.env.ref(EVENT_CRON)
        now = fields.Datetime.now()
        for attempt in range(1, MAX_ATTEMPTS):
            with patch('odoo.fields.Datetime.now', return_value=now):
                self.env['liwan.inbox.event']._liwan_run_events()
            due = now + timedelta(minutes=BACKOFF_MINUTES[attempt - 1])
            self.assertEqual((event.attempts, event.next_attempt_at), (attempt, due))
            self.assertTrue(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id), ('call_at', '=', due)]))
            now = due
        run_when_due(self.env, event)
        self.assertEqual((event.attempts, event.next_attempt_at), (MAX_ATTEMPTS, False))

    def test_an_operator_rerun_is_attempted_at_once(self):
        event = self.broken_event()
        event._liwan_reprocess()
        self.assertFalse(event.next_attempt_at)
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual((event.state, event.attempts), ('failed', 1))

    def test_a_success_clears_the_wait(self):
        event = self.broken_event()
        self.assertTrue(event.next_attempt_at)
        event.payload = self.store_event(self.channel, wa.inbound_text()).payload
        run_when_due(self.env, event)
        self.assertEqual((event.state, event.next_attempt_at), ('done', False))
