# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from datetime import timedelta

from odoo import fields
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueRouteCase
from .fake_consumer import FakeConsumer
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_queue.models.access_service import (
    BOARD_READ,
    TICKETS_CALL,
    TICKETS_ISSUE,
)

KEY = 'attempt-0123456789'
VISIT = 'test.visit'
MOVES = ('recall', 'postpone', 'start', 'finish', 'no-show', 'transfer', 'cancel')
SLIP_KEYS = {
    'number', 'branch_name', 'queue_public_label', 'issued_at', 'heading_ar', 'heading_en', 'footer_ar', 'footer_en',
    'paper', 'output', 'waiting_ahead', 'estimated_wait_minutes',
}


@tagged('post_install', '-at_install', 'liwan')
class TestQueueTicketRoutes(LiwanQueueRouteCase):

    def _issue(self, queue=None, status=200, **body):
        return self.send('POST', 'tickets', {'queue_id': (queue or self.queue_a).id, **body}, status=status)

    def _move(self, ticket, move, json=None, status=200):
        return self.send('POST', f'tickets/{ticket.id}/{move}', json, status=status)

    def test_a_ticket_moves_while_an_operator_is_outside_the_companies_of_the_caller(self):
        former = new_test_user(
            self.env, login='queue_former_operator', groups='liwan_core.group_employee',
            company_id=self.other_company.id, company_ids=[Command.set(self.other_company.ids)],
        )
        self.point_1.operator_id = former
        ticket = self.issue()
        self.call(ticket)
        # ``access.users.read`` narrows the users its holder reads to those of the working company.
        self.sign_in(self.user_with(BOARD_READ, TICKETS_CALL, 'access.users.read', 'access.roles.read'))
        self._move(ticket, 'recall')

    def _assert_every_route(self, ticket, status):
        """Every ticket route answers STATUS."""
        self.send('GET', 'tickets', status=status)
        self._issue(status=status)
        self._assert_every_record_route(ticket, status)

    def _assert_every_record_route(self, ticket, status):
        self.send('GET', f'tickets/{ticket.id}', status=status)
        for move in MOVES:
            self._move(ticket, move, {'queue_id': self.queue_b.id} if move == 'transfer' else None, status=status)

    def test_every_route_answers_the_full_shape(self):
        self.sign_in(self.agent)
        issued = self._issue()
        self.assertEqual(set(issued), {'ticket', 'access', 'slip'})
        self.assertEqual(set(issued['access']), {'ticket_id', 'token'})
        self.assertEqual(set(issued['slip']), SLIP_KEYS)
        self.assert_ticket_shape(issued['ticket'])
        ticket = self.env['liwan.queue.ticket'].browse(issued['ticket']['id'])
        self.assertEqual(self.send('GET', f'tickets/{ticket.id}'), issued['ticket'])
        listed = self.send('GET', 'tickets')
        self.assertEqual((listed['items'], listed['total']), ([issued['ticket']], 1))
        self.call(ticket)
        for move, state, outcome in (
            ('recall', 'called', None), ('postpone', 'waiting', None),
        ):
            answer = self._move(ticket, move)
            self.assert_ticket_shape(answer)
            self.assertEqual((answer['steps'][-1]['state'], answer['steps'][-1]['outcome']), (state, outcome), move)
        self.call(ticket)
        self.assertTrue(self._move(ticket, 'start')['steps'][-1]['started_at'])
        moved = self._move(ticket, 'transfer', {'queue_id': self.queue_b.id})
        self.assert_ticket_shape(moved)
        self.assertEqual(moved['number'], issued['ticket']['number'])
        self.assertEqual([step['outcome'] for step in moved['steps']], ['transferred', None])
        self.assertEqual(moved['steps'][-1]['queue']['id'], self.queue_b.id)
        self.call(ticket)
        self._move(ticket, 'start')
        finished = self._move(ticket, 'finish')
        self.assertEqual((finished['state'], finished['steps'][-1]['outcome'], finished['actions']), ('closed', 'served', []))
        absent, cancelled = self.issue(), self.issue()
        self.call(absent)
        self.assertEqual(self._move(absent, 'no-show')['steps'][-1]['outcome'], 'no_show')
        self.assertEqual(self._move(cancelled, 'cancel')['steps'][-1]['outcome'], 'cancelled')

    def test_a_called_step_names_its_point_destination_and_caller(self):
        ticket = self.issue()
        self.call(ticket)
        self.sign_in(self.agent)
        step = self.send('GET', f'tickets/{ticket.id}')['steps'][-1]
        self.assertEqual(step['point'], {'id': self.point_1.id, 'label': '1'})
        self.assertEqual(step['destination'], {'ar': 'شباك 1', 'en': 'Window 1'})
        self.assertEqual(step['called_by'], {'id': self.env.uid, 'name': self.env.user.name})

    def test_no_capability_a_closed_feature_and_another_company(self):
        own, foreign = self.issue(), self.other_ticket()
        self.sign_in(self.outsider)
        self._assert_every_route(own, 403)
        self.sign_in(self.manager)
        self._assert_every_record_route(foreign, 404)
        self.assertEqual(self._issue(self.other_queue, status=404)['field'], 'queue_id')
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self._assert_every_route(own, 403)
        self.assertEqual((own.step_ids.state, foreign.step_ids.state), ('waiting', 'waiting'))

    def test_issue_answers_ticket_access_and_slip(self):
        self.sign_in(self.agent)
        issued = self._issue()
        ticket = self.env['liwan.queue.ticket'].browse(issued['ticket']['id'])
        self.assertEqual(issued['access'], {'ticket_id': ticket.id, 'token': ticket.access_token})
        self.assertEqual((ticket.source, ticket.priority_class), ('reception', 'walk_in'))
        slip, branch = issued['slip'], self.env.company.name
        self.assertEqual((slip['number'], slip['queue_public_label']), ('A-001', 'الاستقبال'))
        self.assertEqual((slip['branch_name'], slip['heading_ar'], slip['heading_en']), (branch, branch, branch))
        self.assertEqual((slip['footer_ar'], slip['footer_en']), (None, None))
        self.assertEqual((slip['paper'], slip['output'], slip['waiting_ahead']), ('80mm', 'print', 0))
        self.assertEqual(self._issue()['slip']['waiting_ahead'], 1)

    def test_the_slip_follows_the_ticket_settings(self):
        self.env['liwan.queue.settings'].create({
            'ticket_heading_ar': 'أهلًا', 'ticket_footer_en': 'Thank you', 'ticket_paper': '58mm', 'ticket_output': 'both',
        })
        self.sign_in(self.agent)
        slip = self._issue()['slip']
        self.assertEqual((slip['heading_ar'], slip['heading_en']), ('أهلًا', self.env.company.name))
        self.assertEqual((slip['footer_en'], slip['paper'], slip['output']), ('Thank you', '58mm', 'both'))

    def test_a_priority_makes_the_ticket_special(self):
        Priority = self.env['liwan.queue.priority']
        priority = Priority.create({'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        foreign = Priority.create({'company_id': self.other_company.id, 'name_ar': 'أ', 'name_en': 'A'})
        self.sign_in(self.agent)
        ticket = self._issue(priority_id=priority.id)['ticket']
        self.assertEqual(ticket['priority_class'], 'special')
        self.assertEqual(ticket['priority'], {'id': priority.id, 'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        self.assertEqual(self._issue(priority_id=foreign.id, status=422)['field'], 'priority_id')

    def test_a_repeated_request_key_answers_the_first_ticket_and_no_key_issues_again(self):
        self.sign_in(self.agent)
        first, again = self._issue(request_key=KEY), self._issue(request_key=KEY)
        self.assertEqual((again['ticket']['id'], again['ticket']['number']), (first['ticket']['id'], 'A-001'))
        self.assertEqual(again['access'], first['access'])
        self.assertEqual([self._issue()['ticket']['number'] for _ in range(2)], ['A-002', 'A-003'])
        # The key belongs to the user who sent it.
        self.sign_in(self.manager)
        self.assertEqual(self._issue(request_key=KEY)['ticket']['number'], 'A-004')

    def test_the_request_key_is_in_no_response(self):
        self.sign_in(self.agent)
        issued = self._issue(request_key=KEY)
        answers = [issued, self.send('GET', 'tickets'), self.send('GET', f'tickets/{issued["ticket"]["id"]}'), self.send('GET', 'board')]
        self.assertNotIn(KEY, json.dumps(answers))

    def test_a_bad_issue_body_is_422_on_the_field(self):
        self.sign_in(self.agent)
        for field, body in (
            ('queue_id', {}),
            ('queue_id', {'queue_id': 'none'}),
            ('priority_id', {'queue_id': self.queue_a.id, 'priority_id': None}),
            ('request_key', {'queue_id': self.queue_a.id, 'request_key': 'short'}),
            ('request_key', {'queue_id': self.queue_a.id, 'request_key': None}),
            ('display_label', {'queue_id': self.queue_a.id, 'display_label': 'Sara'}),
        ):
            self.assertEqual(self.send('POST', 'tickets', body, status=422)['field'], field, body)
        self.assertFalse(self.env['liwan.queue.ticket'].search([('company_id', '=', self.env.company.id)]))

    def test_staff_issue_ignores_closed_hours(self):
        self.env['liwan.queue.hours'].create({
            'weekday': (self.env['liwan.queue.settings']._liwan_local_now(self.env.company).weekday() + 3) % 7,
            'from_minute': 0, 'to_minute': 60,
        })
        self.assertFalse(self.env['liwan.queue.hours']._liwan_issuing_open(self.queue_a))
        self.sign_in(self.agent)
        self.assertEqual(self._issue()['ticket']['state'], 'open')

    def test_start_on_a_step_a_consumer_owns_is_409_service_owner_mismatch(self):
        FakeConsumer(self, VISIT, owns=True)
        ticket = self.env['liwan.queue.service']._liwan_ensure_ticket(self.queue_a, [(VISIT, '1')], 'booked')
        self.call(ticket)
        self.sign_in(self.agent)
        self.assertEqual(self._move(ticket, 'start', status=409)['code'], 'service_owner_mismatch')
        shown = self.send('GET', f'tickets/{ticket.id}')
        self.assertIs(shown['steps'][-1]['service_owned'], True)
        self.assertEqual(shown['links'], [{'kind': VISIT, 'ref': '1'}])
        self.assertNotIn('start', shown['actions'])

    def test_the_promised_time_comes_from_the_consumer(self):
        visit = FakeConsumer(self, VISIT)
        ticket, plain = self.env['liwan.queue.service']._liwan_ensure_ticket(self.queue_a, [(VISIT, '1')], 'booked'), self.issue()
        visit.promised[ticket.id] = fields.Datetime.to_datetime('2026-01-05 08:30:00')
        self.sign_in(self.agent)
        promised = {item['id']: item['promised_at'] for item in self.send('GET', 'tickets')['items']}
        self.assertEqual(promised, {ticket.id: '2026-01-05T08:30:00Z', plain.id: None})

    def test_a_link_grants_no_queue_capability(self):
        access = self.env['liwan.access.service']
        before = access._liwan_capability_keys(self.agent)
        FakeConsumer(self, VISIT, owns=True)
        ticket = self.env['liwan.queue.service']._liwan_ensure_ticket(self.queue_a, [(VISIT, str(self.outsider.id))], 'booked')
        self.sign_in(self.outsider)
        self._assert_every_route(ticket, 403)
        self.send('GET', 'board', status=403)
        for action in ('open', 'next', 'close'):
            self.send('POST', f'points/{self.point_1.id}/{action}', status=403)
        self.assertEqual(access._liwan_capability_keys(self.agent), before)

    def test_a_board_reader_without_issue_cannot_issue_or_cancel(self):
        ticket = self.issue()
        self.sign_in(self.user_with(BOARD_READ))
        self._issue(status=403)
        self._move(ticket, 'cancel', status=403)
        self.assertEqual(ticket.step_ids.state, 'waiting')
        self.assertEqual(self.send('GET', f'tickets/{ticket.id}')['id'], ticket.id)

    def test_transfer_of_a_waiting_ticket_needs_issue_or_call_and_of_a_called_one_needs_call(self):
        target = {'queue_id': self.queue_b.id}
        issuer, caller = self.user_with(BOARD_READ, TICKETS_ISSUE), self.user_with(BOARD_READ, TICKETS_CALL)
        self.sign_in(self.user_with(BOARD_READ))
        self._move(self.issue(), 'transfer', target, status=403)
        self.sign_in(issuer)
        self._move(self.issue(), 'transfer', target)
        called = self.issue()
        self.call(called)
        self._move(called, 'transfer', target, status=403)
        self.assertEqual(called.step_ids.state, 'called')
        self.sign_in(caller)
        self._move(self.issue(), 'transfer', target)
        self._move(called, 'transfer', target)

    def test_transfer_of_a_closed_ticket_is_409_for_who_issues_only(self):
        ticket = self.issue()
        self.env['liwan.queue.service']._liwan_cancel(ticket)
        self.sign_in(self.user_with(BOARD_READ, TICKETS_ISSUE))
        self.assertEqual(self._move(ticket, 'transfer', {'queue_id': self.queue_b.id}, status=409)['code'], 'conflict')

    def test_transfer_refuses_the_same_and_a_foreign_service(self):
        ticket = self.issue()
        self.sign_in(self.agent)
        for body in ({}, {'queue_id': self.queue_a.id}, {'queue_id': self.other_queue.id}):
            self.assertEqual(self._move(ticket, 'transfer', body, status=422)['field'], 'queue_id', body)

    def test_actions_list_only_what_the_caller_may_do(self):
        waiting, called = self.issue(), self.issue()
        self.call(called)
        for user, of_waiting, of_called in (
            (self.user_with(BOARD_READ), [], []),
            (self.user_with(BOARD_READ, TICKETS_ISSUE), ['transfer', 'cancel'], ['cancel']),
            (self.user_with(BOARD_READ, TICKETS_CALL), ['transfer'], ['recall', 'postpone', 'start', 'no_show', 'transfer']),
            (self.agent, ['transfer', 'cancel'], ['recall', 'postpone', 'start', 'no_show', 'transfer', 'cancel']),
        ):
            self.sign_in(user)
            for ticket, actions in ((waiting, of_waiting), (called, of_called)):
                self.assertEqual(self.send('GET', f'tickets/{ticket.id}')['actions'], actions, user.login)

    def test_action_from_a_wrong_state_is_409_conflict(self):
        ticket = self.issue()
        self.sign_in(self.agent)
        for move in ('recall', 'postpone', 'start', 'finish', 'no-show'):
            self.assertEqual(self._move(ticket, move, status=409)['code'], 'conflict', move)
        self.env['liwan.queue.service']._liwan_start(self.call(ticket))
        self.assertEqual(self._move(ticket, 'cancel', status=409)['code'], 'conflict')
        self.assertEqual(ticket.step_ids.state, 'serving')

    def test_list_filters_by_day_queue_and_step_state_and_pages(self):
        company = self.env.company
        yesterday = fields.Datetime.now() - timedelta(days=1)
        with self.at(yesterday):
            old = self.issue()
        first, called, pharmacy = self.issue(), self.issue(), self.issue(self.queue_b)
        self.call(called)
        self.env['liwan.queue.service']._liwan_cancel(first)
        self.sign_in(self.agent)
        old_day = self.env['liwan.queue.settings']._liwan_today(company, yesterday)
        for query, tickets in (
            ('', first | called | pharmacy),
            (f'day={old_day}', old),
            (f'queue_id={self.queue_b.id}', pharmacy),
            ('step_state=called', called),
            (f'queue_id={self.queue_b.id}&step_state=called', self.env['liwan.queue.ticket']),
            ('open=true', called | pharmacy),
            ('open=false', first),
        ):
            listed = self.send('GET', f'tickets?{query}')
            self.assertEqual([item['id'] for item in listed['items']], tickets.ids, query)
            self.assertEqual(listed['total'], len(tickets), query)
        page = self.send('GET', 'tickets?limit=1&offset=1')
        self.assertEqual(([item['id'] for item in page['items']], page['total']), (called.ids, 3))
        for field, value in (('day', '1-1-2026'), ('queue_id', '0'), ('step_state', 'gone'), ('open', 'maybe'), ('limit', '-1')):
            self.assertEqual(self.send('GET', f'tickets?{field}={value}', status=422)['field'], field)

    def test_archiving_a_service_with_open_steps_is_409(self):
        ticket = self.issue()
        self.sign_in(self.manager)
        path = f'queues/{self.queue_a.id}'
        for state in ('waiting', 'called'):
            self.assertEqual(ticket.step_ids.state, state)
            self.assertEqual(self.send('PATCH', path, {'active': False}, status=409)['code'], 'conflict')
            self.assertTrue(self.queue_a.active)
            if state == 'waiting':
                self.call(ticket)
        self.env['liwan.queue.service']._liwan_cancel(ticket)
        self.assertFalse(self.send('PATCH', path, {'active': False})['active'])

    def test_prefix_change_with_tickets_today_is_409(self):
        with self.at(fields.Datetime.now() - timedelta(days=1)):
            self.env['liwan.queue.service']._liwan_cancel(self.issue(self.queue_b))
        closed = self.issue()
        self.env['liwan.queue.service']._liwan_cancel(closed)
        self.sign_in(self.manager)
        refused = self.send('PATCH', f'queues/{self.queue_a.id}', {'prefix': 'X'}, status=409)
        self.assertEqual((refused['code'], refused['field']), ('conflict', 'prefix'))
        self.assertEqual(self.queue_a.prefix, 'A')
        # The same prefix changes nothing, and a ticket of an earlier day does not hold it.
        self.send('PATCH', f'queues/{self.queue_a.id}', {'prefix': 'A', 'sequence': 1})
        self.assertEqual(self.send('PATCH', f'queues/{self.queue_b.id}', {'prefix': 'X'})['prefix'], 'X')
        self.assertEqual(self._issue(self.queue_b)['ticket']['number'], 'X-001')
