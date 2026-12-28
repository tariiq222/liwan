# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanQueueRouteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_queue.models.access_service import (
    BOARD_READ,
    SETTINGS_MANAGE,
    TICKETS_CALL,
)

POINT_KEYS = {'id', 'label', 'queue_ids', 'active', 'operator', 'opened_at'}
ACTIONS = ('open', 'next', 'close')


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePointRoutes(LiwanQueueRouteCase):

    def _act(self, action, point=None, json=None, status=200):
        return self.send('POST', f'points/{(point or self.point_1).id}/{action}', json, status=status)

    def test_open_and_close_answer_the_point(self):
        self.sign_in(self.agent)
        opened = self._act('open')
        self.assertEqual(set(opened), POINT_KEYS)
        self.assertEqual(opened['operator'], {'id': self.agent.id, 'name': self.agent.name})
        self.assertTrue(opened['opened_at'])
        closed = self._act('close')
        self.assertEqual(set(closed), POINT_KEYS)
        self.assertEqual((closed['operator'], closed['opened_at']), (None, None))

    def test_next_returns_the_ticket_or_null(self):
        self.sign_in(self.agent)
        self._act('open')
        self.assertEqual(self._act('next'), {'ticket': None})
        ticket = self.issue()
        answer = self._act('next')
        self.assertEqual(set(answer), {'ticket'})
        self.assert_ticket_shape(answer['ticket'])
        step = answer['ticket']['steps'][-1]
        self.assertEqual((answer['ticket']['id'], step['state'], step['point']['id']), (ticket.id, 'called', self.point_1.id))
        # The point holds the ticket until it leaves.
        self.assertEqual(self._act('next', status=409)['code'], 'conflict')
        self.assertEqual(self._act('close', status=409)['code'], 'conflict')

    def test_no_capability_a_closed_feature_and_another_company(self):
        foreign = self.env['liwan.queue.point'].create({'company_id': self.other_company.id, 'label': '9'})
        for user in (self.outsider, self.user_with(BOARD_READ)):
            self.sign_in(user)
            for action in ACTIONS:
                self._act(action, status=403)
        self.sign_in(self.manager)
        for action in ACTIONS:
            self._act(action, foreign, status=404)
        set_probe_feature(self, 'queue.enabled', enabled=False)
        for action in ACTIONS:
            self._act(action, status=403)
        self.assertFalse(self.point_1.operator_id or foreign.operator_id)

    def test_only_the_operator_calls_next(self):
        ticket = self.issue()
        self.sign_in(self.agent)
        self._act('next', status=403)
        self._act('open')
        self.sign_in(self.manager)
        self._act('next', status=403)
        self.assertEqual(self._act('open', status=409)['code'], 'conflict')
        self.assertEqual(ticket.step_ids.state, 'waiting')

    def test_a_settings_manager_closes_the_point_of_an_agent_and_opens_none(self):
        self.sign_in(self.agent)
        self._act('open')
        self.sign_in(self.user_with(SETTINGS_MANAGE))
        self._act('open', self.point_2, status=403)
        self.assertIsNone(self._act('close')['operator'])

    def test_pick_narrows_a_service_called_in_separate_lists(self):
        self.queue_a.call_order = 'separate'
        self.issue()
        booked = self.issue(priority_class='booked')
        self.sign_in(self.agent)
        self._act('open')
        for body, field in (({'pick': 'special'}, 'pick'), ({'pick': None}, 'pick'), ({'queue_id': 1}, 'queue_id')):
            self.assertEqual(self._act('next', json=body, status=422)['field'], field, body)
        self.assertEqual(self._act('next', json={'pick': 'booked'})['ticket']['id'], booked.id)

    def test_next_ignores_an_archived_service_of_the_point(self):
        self.queue_b.active = False
        ticket = self.issue()
        self.sign_in(self.agent)
        self.assertEqual(self._act('open')['queue_ids'], (self.queue_a | self.queue_b).ids)
        self.assertEqual(self._act('next')['ticket']['id'], ticket.id)

    def test_an_archived_point_neither_opens_nor_calls(self):
        self.point_1.active = False
        self.sign_in(self.agent)
        self._act('open', status=404)
        self._act('next', status=404)

    def test_archiving_an_open_or_occupied_point_is_409(self):
        self.sign_in(self.agent)
        self._act('open')
        self.sign_in(self.user_with(BOARD_READ, TICKETS_CALL, SETTINGS_MANAGE))
        path = f'points/{self.point_1.id}'
        self.assertEqual(self.send('PATCH', path, {'active': False}, status=409)['code'], 'conflict')
        self._act('close')
        # Occupied with no operator, as when the operator's account was deleted.
        ticket = self.issue()
        self.call(ticket)
        self.assertEqual(self.send('PATCH', path, {'active': False}, status=409)['code'], 'conflict')
        self.assertTrue(self.point_1.active)
        self.env['liwan.queue.service']._liwan_cancel(ticket)
        self.assertFalse(self.send('PATCH', path, {'active': False})['active'])
