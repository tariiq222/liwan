# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import LockError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer

ISSUED = '2026-01-05 07:00:00'
CALLED, CALLED_AT = '2026-01-05 07:10:00', datetime(2026, 1, 5, 7, 10)


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNext(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']
        self.as_agent = self.service.with_user(self.agent)
        self.as_agent._liwan_open_point(self.point_1)

    def _next(self, service=None, queues=None, point=None):
        """The step the agent, or the user of SERVICE, calls to point 1, or to POINT."""
        # Compared with None: a service is an empty recordset, which is false.
        service = self.as_agent if service is None else service
        queues = self.queue_a if queues is None else queues
        point = self.point_1 if point is None else point
        return service._liwan_call_next(queues, point=point)

    def test_next_calls_the_first_step_to_the_point(self):
        consumer = FakeConsumer(self, 'test.kind')
        first, second = self.issue(), self.issue()
        with self.at(CALLED):
            step = self._next()
        self.env.flush_all()
        self.assertEqual(step, first.step_ids)
        self.assertEqual((step.state, step.called_at, step.call_count), ('called', CALLED_AT, 1))
        self.assertEqual((step.called_by_id, step.point_id, step.destination_label), (self.agent, self.point_1, False))
        self.assertEqual(step.point_id._liwan_destination(step.queue_id), {'ar': 'شباك 1', 'en': 'Window 1'})
        self.assertEqual(second.step_ids.state, 'waiting')
        self.assertEqual(consumer.events.count((step.id, 'called')), 1)

    def test_next_on_an_occupied_point_is_409(self):
        first, second = self.issue(), self.issue()
        step = self._next()
        self.assert_refused(409, 'conflict', self._next)
        self.as_agent._liwan_start(step)
        self.assert_refused(409, 'conflict', self._next)
        self.assertEqual((first.step_ids.state, second.step_ids.state), ('serving', 'waiting'))

    def test_next_follows_a_move_that_freed_the_point_in_the_same_transaction(self):
        moves = {
            'postpone': self.as_agent._liwan_postpone,
            'no_show': self.as_agent._liwan_no_show,
            'transfer': lambda step: self.as_agent._liwan_transfer(step, self.queue_b),
            'finish': lambda step: self.as_agent._liwan_finish(self.as_agent._liwan_start(step)),
        }
        # Issued earlier, so that the postponed ticket waits behind the others.
        with self.at(ISSUED):
            for _ticket in range(len(moves) + 1):
                self.issue()
        step = self._next()
        for name, move in moves.items():
            with self.subTest(move=name):
                move(step)
                following = self._next()
                self.env.flush_all()
                self.assertNotEqual(following, step)
                self.assertEqual((following.state, following.point_id), ('called', self.point_1))
                step = following

    def test_next_by_someone_who_is_not_the_operator_is_forbidden(self):
        ticket = self.issue()
        self.assert_refused(403, 'forbidden', self._next, self.service.with_user(self.manager))
        # Nobody operates a closed service point.
        self.assert_refused(403, 'forbidden', self._next, self.as_agent, self.queue_a, self.point_2)
        self.assertEqual(ticket.step_ids.state, 'waiting')

    def test_next_refuses_a_service_the_point_does_not_serve(self):
        self.point_1.queue_ids = self.queue_b
        ticket = self.issue()
        for queues in (self.queue_a, self.queue_a | self.queue_b):
            self.assert_refused(422, 'invalid', self._next, self.as_agent, queues, field='queue_id')
        self.assertEqual(ticket.step_ids.state, 'waiting')

    def test_next_and_open_refuse_an_archived_or_foreign_point(self):
        archived = self.env['liwan.queue.point'].create({'label': '3', 'active': False})
        foreign = self.env['liwan.queue.point'].create({'label': '1', 'company_id': self.other_company.id})
        ticket = self.issue()
        for point in (archived, foreign):
            point.operator_id = self.env.user
            self.assert_refused(404, 'not_found', self._next, self.service, self.queue_a, point)
            self.assert_refused(404, 'not_found', self.service._liwan_open_point, point)
            # Released and stored before the next one: a user operates one point.
            point.operator_id = False
            self.env.flush_all()
        self.assertEqual(ticket.step_ids.state, 'waiting')

    def test_next_refuses_a_service_of_another_company(self):
        self.assert_refused(404, 'not_found', self._next, self.service, self.other_queue, field='queue_id')
        self.assert_refused(
            404, 'not_found', lambda: self.service._liwan_call_next(self.other_queue, destination_label='Lab'),
            field='queue_id',
        )

    def test_next_with_nobody_waiting_returns_nothing(self):
        step = self._next()
        self.assertEqual((step._name, len(step)), ('liwan.queue.ticket.step', 0))
        self.assertEqual(self.point_1.operator_id, self.agent)

    def test_consumer_next_takes_a_destination_label_and_no_point(self):
        first, second = self.issue(), self.issue()
        step = self.service._liwan_call_next(self.queue_a, destination_label='Lab')
        self.env.flush_all()
        self.assertEqual(step, first.step_ids)
        self.assertEqual((step.state, step.point_id.id, step.destination_label), ('called', False, 'Lab'))
        for destination in ({}, {'point': self.point_1, 'destination_label': 'Lab'}):
            with self.assertRaises(ValueError):
                self.as_agent._liwan_call_next(self.queue_a, **destination)
        self.assertEqual(second.step_ids.state, 'waiting')

    def test_a_user_operates_one_point_and_a_taken_point_is_409(self):
        opened_at = self.point_1.opened_at
        self.assertTrue(opened_at)
        self.assert_refused(409, 'conflict', self.as_agent._liwan_open_point, self.point_2)
        as_manager = self.service.with_user(self.manager)
        self.assert_refused(409, 'conflict', as_manager._liwan_open_point, self.point_1)
        self.assertEqual((self.point_1.operator_id, self.point_2.operator_id.id), (self.agent, False))
        # Opening it again, as after a lost answer, changes nothing.
        with self.at(CALLED):
            self.assertEqual(self.as_agent._liwan_open_point(self.point_1), self.point_1)
        self.assertEqual(self.point_1.opened_at, opened_at)
        self.as_agent._liwan_close_point(self.point_1.with_user(self.agent))
        self.assertFalse(self.point_1.operator_id or self.point_1.opened_at)
        as_manager._liwan_open_point(self.point_1)
        self.as_agent._liwan_open_point(self.point_2)
        self.assertEqual((self.point_1.operator_id, self.point_2.operator_id), (self.manager, self.agent))

    @mute_logger('odoo.sql_db')
    def test_a_point_held_in_another_branch_or_archived_refuses_a_second_one(self):
        self.as_agent._liwan_close_point(self.point_1.with_user(self.agent))
        # Stored before another point gets the same operator: one UPDATE of both rows would break the unique index.
        self.env.flush_all()
        archived = self.env['liwan.queue.point'].create({'label': '3', 'active': False})
        # The agent cannot read this one, so only the unique index knows of it.
        foreign = self.env['liwan.queue.point'].create({'label': '1', 'company_id': self.other_company.id})
        for held in (archived, foreign):
            with self.subTest(held=held):
                held.operator_id = self.agent
                self.assert_refused(409, 'conflict', self.as_agent._liwan_open_point, self.point_1)
                self.assertFalse(self.point_1.operator_id)
                held.operator_id = False
                self.env.flush_all()
        self.assertEqual(self.as_agent._liwan_open_point(self.point_1).operator_id, self.agent)

    def test_close_point_refuses_while_a_ticket_is_called_or_serving(self):
        self.issue()
        step = self._next()
        point = self.point_1.with_user(self.agent)
        self.assert_refused(409, 'conflict', self.as_agent._liwan_close_point, point)
        self.as_agent._liwan_start(step)
        self.assert_refused(409, 'conflict', self.as_agent._liwan_close_point, point)
        self.assertEqual(self.point_1.operator_id, self.agent)
        self.as_agent._liwan_finish(step)
        self.assertEqual(self.as_agent._liwan_close_point(point), self.point_1)
        self.assertFalse(self.point_1.operator_id)

    def test_a_point_another_transaction_holds_is_409(self):
        ticket = self.issue()
        point = self.point_1.with_user(self.agent)
        with patch.object(type(self.point_1), 'lock_for_update', side_effect=LockError('held')):
            self.assert_refused(409, 'conflict', self._next)
            self.assert_refused(409, 'conflict', self.as_agent._liwan_open_point, point)
            self.assert_refused(409, 'conflict', self.as_agent._liwan_close_point, point)
        self.assertEqual((ticket.step_ids.state, self.point_1.operator_id), ('waiting', self.agent))
