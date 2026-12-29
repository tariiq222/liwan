# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import LockError
from odoo.tests import tagged

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer

ISSUED, MOVED = '2026-01-05 07:00:00', '2026-01-05 07:10:00'
ISSUED_AT, MOVED_AT = datetime(2026, 1, 5, 7), datetime(2026, 1, 5, 7, 10)
KIND = 'test.visit'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueTransitions(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']

    def _called(self, point=None, **kwargs):
        """The step of a new ticket issued at 07:00 and called at once."""
        with self.at(ISSUED):
            return self.call(self.issue(**kwargs), point)

    def _set(self, **values):
        self.env['liwan.queue.settings'].create(values)

    def _assert_left(self, step, outcome):
        self.assertEqual((step.state, step.outcome, step.left_at), ('left', outcome, MOVED_AT))

    def test_mark_called_needs_exactly_one_of_point_and_destination_label(self):
        first, second = self.issue().step_ids, self.issue().step_ids
        for destination in ({}, {'point': self.point_1, 'destination_label': 'Lab'}):
            with self.assertRaises(ValueError):
                self.service._liwan_mark_called(first, **destination)
        self.assertEqual(first.state, 'waiting')
        with self.at(MOVED):
            self.service.with_user(self.agent)._liwan_mark_called(first.with_user(self.agent), point=self.point_1)
            self.service._liwan_mark_called(second, destination_label='Lab')
        self.env.flush_all()
        self.assertEqual((first.state, first.called_at, first.call_count), ('called', MOVED_AT, 1))
        self.assertEqual((first.called_by_id, first.point_id, first.destination_label), (self.agent, self.point_1, False))
        self.assertEqual((second.point_id.id, second.destination_label), (False, 'Lab'))

    def test_recall_counts_up_to_the_limit_then_conflicts(self):
        step = self._called()
        self.assertEqual(step.call_count, 1)
        with self.at(MOVED):
            for count in (2, 3):
                self.assertEqual(self.service._liwan_recall(step), step)
                self.assertEqual(step.call_count, count)
        self.assert_refused(409, 'conflict', self.service._liwan_recall, step)
        # The first call ended the wait, so a recall leaves its time alone.
        self.assertEqual((step.call_count, step.state, step.called_at), (3, 'called', ISSUED_AT))

    def test_postpone_requeues_at_now_and_marks_sent_back(self):
        step = self._called()
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_postpone(step), step)
        self.assertEqual((step.state, step.queued_at, step.entered_at), ('waiting', MOVED_AT, ISSUED_AT))
        self.assertEqual((step.sent_back, step.call_count), (True, 0))
        self.assertFalse(step.point_id or step.called_at or step.called_by_id or step.outcome)
        self.assertEqual(self._called().point_id, self.point_1)
        self.env.flush_all()

    def test_start_sets_started_at_and_fires_service_started_once(self):
        consumer = FakeConsumer(self, KIND)
        step = self._called()
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_start(step), step)
        self.assertEqual((step.state, step.started_at), ('serving', MOVED_AT))
        self.assertEqual(consumer.events.count((step.id, 'service_started')), 1)

    def test_answer_fires_service_started_once_and_leaves_started_at_empty(self):
        consumer = FakeConsumer(self, KIND, owns=True)
        step = self._called(links=[(KIND, '1')])
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_answer((KIND, '1')), step)
        self.assertEqual((step.state, step.started_at), ('serving', False))
        self.assertEqual(consumer.events.count((step.id, 'service_started')), 1)

    def test_finish_serves_closes_the_ticket_and_erases_the_label(self):
        step = self._called(display_label='N. A.')
        self.service._liwan_start(step)
        self.assertEqual(step.ticket_id.display_label, 'N. A.')
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_finish(step), step)
        self._assert_left(step, 'served')
        self.assertEqual((step.ticket_id.state, step.ticket_id.display_label), ('closed', False))
        self.assertFalse(step.auto_closed)

    def test_no_show_close_closes_the_ticket(self):
        step = self._called(display_label='N. A.')
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_no_show(step), step)
        self._assert_left(step, 'no_show')
        self.assertEqual((step.ticket_id.state, step.ticket_id.display_label), ('closed', False))

    def test_no_show_back_of_line_opens_a_sent_back_step_with_the_same_number(self):
        self.queue_a.no_show_action = 'back_of_line'
        step = self._called(display_label='N. A.')
        ticket, number = step.ticket_id, step.ticket_id.number
        with self.at(MOVED):
            again = self.service._liwan_no_show(step)
        self._assert_left(step, 'no_show')
        self.assertEqual(ticket.step_ids, step + again)
        self.assertEqual((again.state, again.queue_id, again.sent_back), ('waiting', self.queue_a, True))
        self.assertEqual((again.entered_at, again.queued_at, again.call_count), (MOVED_AT, MOVED_AT, 0))
        self.assertEqual((ticket.state, ticket.number, ticket.display_label), ('open', number, 'N. A.'))

    def test_transfer_keeps_the_number(self):
        with self.at(ISSUED):
            waiting = self.issue().step_ids
        called, serving = self._called(), self._called(self.point_2)
        self.service._liwan_start(serving)
        for step in (waiting, called, serving):
            ticket, number = step.ticket_id, step.ticket_id.number
            with self.at(MOVED):
                moved = self.service._liwan_transfer(step, self.queue_b)
            self._assert_left(step, 'transferred')
            self.assertEqual(ticket.step_ids, step + moved)
            self.assertEqual((moved.state, moved.queue_id, moved.entered_at), ('waiting', self.queue_b, MOVED_AT))
            self.assertFalse(moved.sent_back or moved.point_id or moved.started_at)
            self.assertEqual((ticket.state, ticket.number), ('open', number))

    def test_transfer_position_keep_time_copies_queued_at_and_end_uses_now(self):
        with self.at(ISSUED):
            first, second = self.issue().step_ids, self.issue().step_ids
        with self.at(MOVED):
            self.assertEqual(self.service._liwan_transfer(first, self.queue_b).queued_at, ISSUED_AT)
            self._set(transfer_position='end')
            self.assertEqual(self.service._liwan_transfer(second, self.queue_b).queued_at, MOVED_AT)

    def test_transfer_refuses_the_same_an_archived_or_a_foreign_service(self):
        step = self.issue().step_ids
        self.queue_b.active = False
        for queue in (self.queue_a, self.queue_b, self.other_queue):
            self.assert_refused(422, 'invalid', self.service._liwan_transfer, step, queue, field='queue_id')
        self.assertEqual((step.state, step.ticket_id.step_ids), ('waiting', step))

    def test_cancel_closes_from_waiting_or_called_and_conflicts_from_serving(self):
        with self.at(ISSUED):
            waiting = self.issue().step_ids
        for step in (waiting, self._called()):
            with self.at(MOVED):
                self.assertEqual(self.service._liwan_cancel(step.ticket_id), step.ticket_id)
            self._assert_left(step, 'cancelled')
            self.assertEqual(step.ticket_id.state, 'closed')
        serving = self._called()
        self.service._liwan_start(serving)
        self.assert_refused(409, 'conflict', self.service._liwan_cancel, serving.ticket_id)
        self.assertEqual((serving.state, serving.ticket_id.state), ('serving', 'open'))

    def test_answer_moves_waiting_or_called_to_serving(self):
        FakeConsumer(self, KIND, owns=True)
        waiting = self.issue(links=[(KIND, '1')]).step_ids
        called = self._called(links=[(KIND, '2')])
        for ref, step in (('1', waiting), ('2', called)):
            self.assertEqual(self.service._liwan_answer((KIND, ref)), step)
            self.assertEqual(step.state, 'serving')

    def test_close_by_link_leaves_served_or_cancelled(self):
        FakeConsumer(self, KIND, owns=True)
        # The owner of a step may also cancel it after its service began.
        for ref, answered, outcome in (('1', True, 'served'), ('2', True, 'cancelled'), ('3', False, 'cancelled')):
            ticket = self.issue(links=[(KIND, ref)], display_label='N. A.')
            if answered:
                self.service._liwan_answer((KIND, ref))
            with self.at(MOVED):
                self.assertEqual(self.service._liwan_close((KIND, ref), outcome), ticket)
            self._assert_left(ticket.step_ids, outcome)
            self.assertEqual((ticket.state, ticket.display_label), ('closed', False))
        with self.assertRaises(ValueError):
            self.service._liwan_close((KIND, '1'), 'no_show')

    def test_every_action_from_a_wrong_state_is_409_and_changes_nothing(self):
        consumer = FakeConsumer(self, KIND, owns=True)
        steps = {
            state: self.issue(links=[(KIND, state)]).step_ids for state in ('waiting', 'called', 'serving', 'left')
        }
        self.call(steps['called'].ticket_id)
        self.service._liwan_answer((KIND, 'serving'))
        self.service._liwan_cancel(steps['left'].ticket_id)
        self.assertEqual([step.state for step in steps.values()], list(steps))
        service = self.service
        # action: (the states it starts from, whether the consumer has to own the step, the call)
        actions = {
            'recall': (('called',), False, service._liwan_recall),
            'postpone': (('called',), False, service._liwan_postpone),
            'start': (('called',), False, service._liwan_start),
            'finish': (('serving',), False, service._liwan_finish),
            'no_show': (('called',), False, service._liwan_no_show),
            'transfer': (('waiting', 'called', 'serving'), False, lambda step: service._liwan_transfer(step, self.queue_b)),
            'cancel': (('waiting', 'called'), False, lambda step: service._liwan_cancel(step.ticket_id)),
            'answer': (('waiting', 'called'), True, lambda step: service._liwan_answer((KIND, step.ticket_id.link_ids.ref))),
            'close': (('serving',), True, lambda step: service._liwan_close((KIND, step.ticket_id.link_ids.ref), 'served')),
        }

        def stored():
            self.env.invalidate_all()
            records = [*steps.values(), *(step.ticket_id for step in steps.values())]
            return [record.read() for record in records]

        before, events = stored(), list(consumer.events)
        for action, (allowed, owned, move) in actions.items():
            consumer.owns = owned
            for state, step in steps.items():
                if state not in allowed:
                    with self.subTest(action=action, state=state):
                        self.assert_refused(409, 'conflict', move, step)
        self.assertEqual(stored(), before)
        self.assertEqual(consumer.events, events)

    def test_a_step_another_transaction_holds_is_409(self):
        step = self.issue().step_ids
        with patch.object(type(step), 'lock_for_update', side_effect=LockError('held')):
            self.assert_refused(409, 'conflict', self.service._liwan_cancel, step.ticket_id)
        self.assertEqual(step.state, 'waiting')

    def test_allowed_actions_follow_state_limit_and_service_ownership(self):
        consumer = FakeConsumer(self, KIND)
        allowed = self.service._liwan_allowed_actions
        self._set(recall_limit=2)
        step = self.issue(links=[(KIND, '1')]).step_ids
        self.assertEqual(allowed(step), {'transfer', 'cancel'})
        self.call(step.ticket_id)
        called = {'recall', 'postpone', 'start', 'no_show', 'transfer', 'cancel'}
        self.assertEqual(allowed(step), called)
        consumer.owns = True
        self.assertEqual(allowed(step), called - {'start'})
        consumer.owns = False
        self.service._liwan_recall(step)
        self.assertEqual(allowed(step), called - {'recall'})
        self.service._liwan_start(step)
        self.assertEqual(allowed(step), {'finish', 'transfer'})
        consumer.owns = True
        self.assertEqual(allowed(step), {'transfer'})
        consumer.owns = False
        self.service._liwan_finish(step)
        self.assertEqual(allowed(step), frozenset())

    def test_events_reach_the_links_hook_in_order(self):
        consumer = FakeConsumer(self, KIND)
        step = self._called()
        self.service._liwan_recall(step)
        self.service._liwan_start(step)
        self.service._liwan_finish(step)
        self.assertEqual(consumer.events, [
            (step.id, event) for event in ('issued', 'called', 'service_started', 'step_left', 'ticket_closed')
        ])
        # A ticket that waits again is left once and stays open.
        consumer.events.clear()
        other = self.issue().step_ids
        self.service._liwan_transfer(other, self.queue_b)
        self.assertEqual(consumer.events, [(other.id, 'issued'), (other.id, 'step_left')])

    def test_a_change_notifies_the_operators_of_open_points(self):
        self.point_1.write({'operator_id': self.agent.id, 'queue_ids': [(6, 0, self.queue_a.ids)]})
        self.point_2.write({'operator_id': self.manager.id, 'queue_ids': [(6, 0, self.queue_b.ids)]})
        self.env['liwan.queue.point'].create({'label': '3', 'queue_ids': [(6, 0, self.queue_a.ids)]})  # not open
        agent, manager = self.agent.partner_id, self.manager.partner_id

        def sent(move, *args):
            """``[(partner, queue ids)]`` told by MOVE."""
            with patch.object(type(self.env['bus.bus']), '_sendone') as sendone:
                move(*args)
            told = []
            for (partner, channel, payload), _kwargs in sendone.call_args_list:
                self.assertEqual((channel, set(payload)), ('liwan/queue', {'company_id', 'queue_ids'}))
                self.assertEqual(payload['company_id'], self.env.company.id)
                told.append((partner, payload['queue_ids']))
            return told

        about_a = [(agent, self.queue_a.ids)]
        self.assertEqual(sent(self.issue), about_a)
        step = self.issue().step_ids
        self.assertEqual(sent(self.call, step.ticket_id), about_a)
        for move in ('_liwan_recall', '_liwan_postpone'):
            self.assertEqual(sent(getattr(self.service, move), step), about_a, move)
        self.call(step.ticket_id)
        self.assertEqual(sent(self.service._liwan_start, step), about_a)
        both = [self.queue_a.id, self.queue_b.id]
        self.assertCountEqual(sent(self.service._liwan_transfer, step, self.queue_b), [(agent, both), (manager, both)])
        self.assertEqual(sent(self.service._liwan_cancel, step.ticket_id), [(manager, self.queue_b.ids)])
