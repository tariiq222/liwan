# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer

VISIT, BOOKING = 'test.visit', 'test.booking'
MISMATCH = 'service_owner_mismatch'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueConsumerContract(LiwanQueueCase):
    """What a bridge may rely on, driven by test-only consumers: no other application is installed."""

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']

    def _ensure(self, *links):
        return self.service._liwan_ensure_ticket(self.queue_a, list(links), 'booked')

    def _by_agent(self, action, record):
        """ACTION on RECORD, a step or a service point, by the agent, with the agent's own access."""
        return getattr(self.service.with_user(self.agent), action)(record.with_user(self.agent))

    def test_a_test_only_consumer_registers_a_kind_and_drives_a_ticket(self):
        visit = FakeConsumer(self, VISIT, owns=True)
        ticket = self._ensure((VISIT, '1'))
        step = ticket.step_ids
        self.assertEqual(self.service._liwan_answer((VISIT, '1')), step)
        self.assertEqual(self.service._liwan_close((VISIT, '1'), 'served'), ticket)
        self.assertEqual((ticket.state, step.outcome), ('closed', 'served'))
        self.assertEqual(visit.events, [
            (step.id, event) for event in ('issued', 'service_started', 'step_left', 'ticket_closed')
        ])

    def test_a_consumer_answered_and_closed_ticket_was_served_without_started_at(self):
        FakeConsumer(self, VISIT, owns=True)
        ticket = self._ensure((VISIT, '1'))
        self.service._liwan_answer((VISIT, '1'))
        self.service._liwan_close((VISIT, '1'), 'served')
        self.assertIs(ticket.step_ids.started_at, False)
        self.assertEqual(ticket.step_ids.outcome, 'served')
        self.assertIs(ticket._liwan_was_served(), True)

    def test_a_no_show_or_cancelled_ticket_was_not_served(self):
        absent, cancelled = self.issue(), self.issue()
        self.service._liwan_no_show(self.call(absent))
        self.service._liwan_cancel(cancelled)
        for ticket in (absent, cancelled):
            self.assertEqual(ticket.state, 'closed')
            self.assertIs(ticket._liwan_was_served(), False)

    def test_another_consumers_answer_or_close_on_an_owned_step_is_refused(self):
        FakeConsumer(self, VISIT, owns=True)
        FakeConsumer(self, BOOKING)
        ticket = self._ensure((BOOKING, '1'), (VISIT, '1'))
        self.assert_refused(409, MISMATCH, self.service._liwan_answer, (BOOKING, '1'))
        self.assertEqual(ticket.step_ids.state, 'waiting')
        for state in ('waiting', 'serving'):
            for outcome in ('served', 'cancelled'):
                self.assert_refused(409, MISMATCH, self.service._liwan_close, (BOOKING, '1'), outcome)
            self.assertEqual((ticket.state, ticket.step_ids.state), ('open', state))
            if state == 'waiting':
                self.service._liwan_answer((VISIT, '1'))

    def test_agent_start_and_finish_on_an_owned_step_are_refused(self):
        FakeConsumer(self, VISIT, owns=True)
        ticket = self._ensure((VISIT, '1'))
        step = self.call(ticket)
        self.assert_refused(409, MISMATCH, self._by_agent, '_liwan_start', step)
        self.assertEqual((step.state, step.started_at), ('called', False))
        self.service._liwan_answer((VISIT, '1'))
        self.assert_refused(409, MISMATCH, self._by_agent, '_liwan_finish', step)
        self.assertEqual((step.state, ticket.state), ('serving', 'open'))

    def test_on_a_queue_owned_step_a_consumer_may_only_cancel(self):
        FakeConsumer(self, BOOKING)
        waiting, called, serving = (self._ensure((BOOKING, ref)) for ref in ('1', '2', '3'))
        self.call(called)
        self.service._liwan_start(self.call(serving, self.point_2))
        for ref in ('1', '2', '3'):
            self.assert_refused(409, MISMATCH, self.service._liwan_answer, (BOOKING, ref))
            self.assert_refused(409, MISMATCH, self.service._liwan_close, (BOOKING, ref), 'served')
        self.assert_refused(409, MISMATCH, self.service._liwan_close, (BOOKING, '3'), 'cancelled')
        self.assertEqual([ticket.step_ids.state for ticket in (waiting, called, serving)], ['waiting', 'called', 'serving'])
        for ref, ticket in (('1', waiting), ('2', called)):
            self.assertEqual(self.service._liwan_close((BOOKING, ref), 'cancelled'), ticket)
            self.assertEqual((ticket.state, ticket.step_ids.outcome), ('closed', 'cancelled'))

    def test_two_consumers_on_one_ticket_keep_the_served_outcome(self):
        served_at_event = []

        class WatchingConsumer(FakeConsumer):
            def _on_step_event(self, answer, step, event):
                super()._on_step_event(answer, step, event)
                if event == 'ticket_closed':
                    served_at_event.append((self.kind, step.ticket_id._liwan_was_served()))

        booking, visit = WatchingConsumer(self, BOOKING), WatchingConsumer(self, VISIT, owns=True)
        step = self._ensure((BOOKING, '1')).step_ids
        self.assertEqual(self._ensure((BOOKING, '1'), (VISIT, '1')).step_ids, step)
        self.service._liwan_answer((VISIT, '1'))
        self.service._liwan_close((VISIT, '1'), 'served')
        self.assertEqual(served_at_event, [(BOOKING, True), (VISIT, True)])
        self.assertEqual(booking.events.count((step.id, 'service_started')), 1)
        self.assertEqual(booking.events, visit.events)

    def test_a_consumer_switched_off_hands_its_steps_back_to_the_queue(self):
        visit = FakeConsumer(self, VISIT, owns=True)
        ticket = self._ensure((VISIT, '1'))
        step = self.service._liwan_answer((VISIT, '1'))
        visit.enabled = False
        self.assertEqual(self.service._liwan_allowed_actions(step), {'finish', 'transfer'})
        self._by_agent('_liwan_finish', step)
        self.assertEqual(self.env['liwan.queue.links']._liwan_dump_link(ticket.link_ids), {'kind': VISIT})
        self.assertEqual(ticket.state, 'closed')
        self.assertTrue(ticket._liwan_was_served())

    def test_queues_without_links_work_while_a_consumer_is_switched_off(self):
        visit = FakeConsumer(self, VISIT, owns=True)
        visit.enabled = False
        ticket = self.issue()
        self._by_agent('_liwan_open_point', self.point_1)
        step = self.service.with_user(self.agent)._liwan_call_next(self.queue_a, point=self.point_1)
        self.assertEqual(step.ticket_id, ticket)
        self._by_agent('_liwan_start', step)
        self._by_agent('_liwan_finish', step)
        self.assertEqual((step.state, step.outcome, ticket.state), ('left', 'served', 'closed'))
        self.assertTrue(step.started_at)
        self.assertEqual(visit.events, [])
