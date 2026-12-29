# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime

from odoo.tests import tagged

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer

NOW = datetime(2026, 1, 5, 9)
KIND = 'test.booking'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueOrdering(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']

    def _arrived(self, time, priority_class='walk_in', queue=None, promised=None, **kwargs):
        """A ticket issued today at TIME (UTC), with an appointment at PROMISED."""
        with self.at(f'2026-01-05 {time}:00'):
            ticket = self.issue(queue, priority_class=priority_class, **kwargs)
        if promised:
            self.consumer.promised[ticket.id] = datetime.fromisoformat(f'2026-01-05 {promised}:00')
        return ticket

    def _priority(self, weight):
        return self.env['liwan.queue.priority'].create({'name_ar': 'أولوية', 'name_en': 'Priority', 'weight': weight})

    def _waiting(self, queues=None, pick=None):
        """The waiting tickets of QUEUES (service A when None) in call order."""
        queues = self.queue_a if queues is None else queues
        step_ids = self.env['liwan.queue.ordering']._liwan_ordered_waiting(queues, NOW, pick)
        return [step.ticket_id for step in self.env['liwan.queue.ticket.step'].browse(step_ids)]

    def _call(self, times, queues=None):
        """The tickets of TIMES calls of a consumer for QUEUES (service A when None)."""
        queues = self.queue_a if queues is None else queues
        with self.at(NOW):
            return [
                self.service._liwan_call_next(queues, destination_label='Lab').ticket_id
                for _call in range(times)
            ]

    def test_special_goes_first_by_weight_then_queued_at(self):
        light, heavy = self._priority(1), self._priority(5)
        walk_in = self._arrived('07:00')
        booked = self._arrived('07:01', 'booked')
        first_light = self._arrived('07:02', 'special', priority=light)
        first_heavy = self._arrived('07:03', 'special', priority=heavy)
        second_heavy = self._arrived('07:04', 'special', priority=heavy)
        for call_order in ('promised_time', 'arrival', 'separate'):
            self.queue_a.call_order = call_order
            self.assertEqual(self._waiting(), [first_heavy, second_heavy, first_light, walk_in, booked], call_order)

    def test_promised_time_puts_in_window_booked_ahead_by_appointment_time(self):
        self.consumer = FakeConsumer(self, KIND)
        walk_in = self._arrived('07:00')
        early = self._arrived('07:01', 'booked', promised='07:41')
        later_appointment = self._arrived('07:02', 'booked', promised='07:15')
        sooner_appointment = self._arrived('07:03', 'booked', promised='07:13')
        late = self._arrived('07:04', 'booked', promised='06:48')
        same_appointment = self._arrived('07:05', 'booked', promised='07:13')
        self.assertEqual(
            self._waiting(), [sooner_appointment, same_appointment, later_appointment, walk_in, early, late],
        )

    def test_the_window_includes_both_ends(self):
        self.consumer = FakeConsumer(self, KIND)
        self.queue_a.write({'window_before_minutes': 10, 'window_after_minutes': 5})
        walk_in = self._arrived('07:00')
        too_early = self._arrived('07:01', 'booked', promised='07:12')
        earliest = self._arrived('07:02', 'booked', promised='07:12')
        latest = self._arrived('07:03', 'booked', promised='06:58')
        too_late = self._arrived('07:04', 'booked', promised='06:58')
        self.assertEqual(self._waiting(), [latest, earliest, walk_in, too_early, too_late])

    def test_promised_time_without_a_consumer_equals_arrival(self):
        tickets = [self._arrived('07:00'), self._arrived('07:01', 'booked'), self._arrived('07:02')]
        self.assertEqual(self.queue_a.call_order, 'promised_time')
        self.assertEqual(self._waiting(), tickets)

    def test_a_sent_back_booked_step_is_ordinary(self):
        self.consumer = FakeConsumer(self, KIND)
        booked = self._arrived('07:00', 'booked', promised='07:05')
        walk_in = self._arrived('07:01')
        self.assertEqual(self._waiting(), [booked, walk_in])
        with self.at('2026-01-05 07:02:00'):
            self.service._liwan_postpone(self.call(booked))
        self.assertEqual(self._waiting(), [walk_in, booked])

    def test_arrival_ignores_the_class(self):
        self.consumer = FakeConsumer(self, KIND)
        self.queue_a.call_order = 'arrival'
        tickets = [
            self._arrived('07:00'), self._arrived('07:01', 'booked', promised='07:01'), self._arrived('07:02'),
        ]
        self.assertEqual(self._waiting(), tickets)

    def test_booked_first(self):
        self.queue_a.call_order = 'booked_first'
        walk_in, booked = self._arrived('07:00'), self._arrived('07:01', 'booked')
        last_walk_in, last_booked = self._arrived('07:02'), self._arrived('07:03', 'booked')
        self.assertEqual(self._waiting(), [booked, last_booked, walk_in, last_walk_in])

    def test_ratio_two_booked_per_walk_in(self):
        self.queue_a.call_order = 'ratio'
        w1, w2, w3 = (self._arrived(f'07:0{minute}') for minute in range(3))
        b1, b2, b3, b4 = (self._arrived(f'07:1{minute}', 'booked') for minute in range(4))
        expected = [b1, b2, w1, b3, b4, w2, w3]
        self.assertEqual(self._waiting(), expected)
        # Call by call the order goes on from the calls already made.
        self.assertEqual(self._call(7), expected)

    def test_ratio_counts_neither_special_calls_nor_another_service(self):
        self.queue_a.call_order = 'ratio'
        self.queue_a.booked_ratio = 1
        self._arrived('07:00', 'booked', self.queue_b)
        self._call(1, self.queue_b)
        special = self._arrived('07:01', 'special', priority=self._priority(1))
        self.assertEqual(self._call(1), [special])
        walk_in, booked = self._arrived('07:02'), self._arrived('07:03', 'booked')
        self.assertEqual(self._waiting(), [booked, walk_in])

    def test_ratio_starts_over_with_the_branch_day(self):
        self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})
        # Riyadh is UTC+3: the branch day of NOW began at 21:00 UTC.
        for queue, called_at, first in (
            (self.queue_a, '2026-01-04 20:30:00', 'booked'), (self.queue_b, '2026-01-04 21:30:00', 'walk_in'),
        ):
            queue.write({'call_order': 'ratio', 'booked_ratio': 1})
            with self.at(called_at):
                self.issue(queue, priority_class='booked')
                self.service._liwan_call_next(queue, destination_label='Lab')
            self._arrived('07:00', queue=queue)
            self._arrived('07:01', 'booked', queue)
            self.assertEqual(self._waiting(queue)[0].priority_class, first, called_at)

    def test_ratio_calls_what_waits_when_one_class_is_empty(self):
        self.queue_a.call_order = 'ratio'
        walk_ins = [self._arrived('07:00'), self._arrived('07:01')]
        self.assertEqual(self._waiting(), walk_ins)
        self.assertEqual(self._call(2), walk_ins)
        booked = [self._arrived(f'07:1{minute}', 'booked') for minute in range(3)]
        self.assertEqual(self._call(3), booked)

    def test_separate_pick_narrows_to_one_class_and_no_pick_is_arrival(self):
        self.queue_a.call_order = 'separate'
        walk_in, booked, last = self._arrived('07:00'), self._arrived('07:01', 'booked'), self._arrived('07:02')
        self.assertEqual(self._waiting(pick='booked'), [booked])
        self.assertEqual(self._waiting(pick='walk_in'), [walk_in, last])
        self.assertEqual(self._waiting(), [walk_in, booked, last])
        # Another order has one list, which a pick leaves whole.
        self.queue_a.call_order = 'arrival'
        self.assertEqual(self._waiting(pick='booked'), [walk_in, booked, last])

    def test_a_pick_never_holds_back_a_special_ticket(self):
        self.queue_a.call_order = 'separate'
        walk_in, booked = self._arrived('07:00'), self._arrived('07:01', 'booked')
        special = self._arrived('07:02', 'special', priority=self._priority(1))
        self.assertEqual(self._waiting(pick='booked'), [special, booked])
        self.assertEqual(self._waiting(pick='walk_in'), [special, walk_in])

    def test_a_pick_leaves_the_other_services_of_the_point_whole(self):
        self.queue_a.call_order = 'separate'
        walk_in_a = self._arrived('07:00')
        walk_in_b = self._arrived('07:01', queue=self.queue_b)
        booked_a = self._arrived('07:02', 'booked')
        booked_b = self._arrived('07:03', 'booked', self.queue_b)
        both = self.queue_a | self.queue_b
        self.assertEqual(self._waiting(both, pick='booked'), [walk_in_b, booked_a, booked_b])
        self.assertEqual(self._waiting(both, pick='walk_in'), [walk_in_a, walk_in_b, booked_b])

    def test_a_point_of_two_services_takes_special_first_then_the_oldest(self):
        self.queue_a.call_order = 'booked_first'
        first_a = self._arrived('07:00')
        first_b = self._arrived('07:01', queue=self.queue_b)
        booked_a = self._arrived('07:02', 'booked')
        special_b = self._arrived('07:03', 'special', self.queue_b, priority=self._priority(1))
        special_a = self._arrived('07:04', 'special', priority=self._priority(5))
        # Service A offers its booked ticket before its older walk-in, so service B's 07:01 comes before both.
        expected = [special_a, special_b, first_b, booked_a, first_a]
        self.assertEqual(self._waiting(self.queue_a | self.queue_b), expected)
        self.assertEqual(self._call(5, self.queue_a | self.queue_b), expected)

    def test_only_waiting_steps_of_the_asked_services_are_ordered(self):
        called, waiting = self._arrived('07:00'), self._arrived('07:01')
        other = self._arrived('07:02', queue=self.queue_b)
        self.call(called)
        self.assertEqual(self._waiting(), [waiting])
        self.assertEqual(self._waiting(self.queue_b), [other])
        self.assertEqual(self._waiting(self.env['liwan.queue.queue']), [])
