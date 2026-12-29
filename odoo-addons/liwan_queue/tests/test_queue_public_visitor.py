# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase
from odoo.addons.liwan_queue.controllers.public_visitors import (
    ENTRY_ISSUE_COUNTER,
    ENTRY_ISSUE_LIMIT,
    ENTRY_READ_COUNTER,
    ENTRY_READ_LIMIT,
    TICKET_COUNTER,
    TICKET_LIMIT,
)

TICKET_KEYS = {
    'number', 'branch_name', 'queue_public_label', 'state', 'label', 'destination', 'waiting_ahead',
    'estimated_wait_minutes', 'can_cancel',
}
KEY = 'attempt-0123456789'


@tagged('post_install', '-at_install', 'liwan')
class TestQueuePublicVisitor(LiwanQueueDeviceCase):

    def setUp(self):
        super().setUp()
        self.settings = self.env['liwan.queue.settings'].create({'mobile_issuing': True})
        self.entry = {'branch_id': self.env.company.id, 'token': self.settings.public_token}
        self.service = self.env['liwan.queue.service']

    def _take(self, status=200, **body):
        """The answer to a phone's issue for service A under ``KEY``, unless BODY says otherwise."""
        return self.answer('entry/tickets', {**self.entry, 'queue_id': self.queue_a.id, 'request_key': KEY, **body}, status)

    def _request(self, ticket, action=''):
        """The path and body that open TICKET, or do ACTION on it."""
        return f'tickets/{ticket.id}{action}', {'token': ticket.access_token}

    def _tickets(self):
        return self.env['liwan.queue.ticket'].search([])

    def test_entry_lists_the_active_services_of_the_branch(self):
        self.issue(self.queue_b)
        self.queue_a.copy({'prefix': 'Z', 'active': False})
        config = self.answer('entry', self.entry)
        self.assertEqual(set(config), {'branch_name', 'queues'})
        self.assertEqual(config['branch_name'], self.env.company.name)
        self.assertEqual(config['queues'], [{
            'id': queue.id, 'public_label': queue.public_label, 'issuing_open': True, 'waiting': waiting,
            'estimated_wait_minutes': None,
        } for queue, waiting in ((self.queue_a, 0), (self.queue_b, 1))])

    def test_entry_needs_mobile_issuing_and_the_branch_token(self):
        foreign = self.env['liwan.queue.settings'].create({'company_id': self.other_company.id, 'mobile_issuing': True})
        for path, extra in (('entry', {}), ('entry/tickets', {'queue_id': self.queue_a.id, 'request_key': KEY})):
            for body in (
                {**self.entry, 'token': foreign.public_token},
                {**self.entry, 'branch_id': self.other_company.id},
                {'branch_id': self.other_company.id, 'token': foreign.public_token},
                {'branch_id': str(self.env.company.id), 'token': self.settings.public_token},
                {'branch_id': self.env.company.id},
                {},
            ):
                self.answer(path, {**extra, **body}, status=404)
        self.settings.mobile_issuing = False
        self.answer('entry', self.entry, status=404)
        self._take(404)
        self.assertFalse(self._tickets())

    def test_entry_issues_a_walk_in_ticket_whose_access_opens_it(self):
        answer = self._take()
        ticket = self._tickets()
        self.assertEqual(set(answer), {'access', 'slip'})
        self.assertEqual((ticket.source, ticket.priority_class, ticket.step_ids.queue_id), ('mobile', 'walk_in', self.queue_a))
        access = answer['access']
        view = self.answer(f'tickets/{access["ticket_id"]}', {'token': access['token']})
        self.assertEqual((view['number'], answer['slip']['number']), (ticket.number, ticket.number))

    def test_entry_offers_no_priority(self):
        self.assertEqual(self._take(422, priority_id=1)['field'], 'priority_id')

    def test_entry_issue_refuses_a_service_that_the_branch_does_not_offer(self):
        self.queue_b.active = False
        for queue_id in (self.queue_b.id, self.other_queue.id):
            answer = self._take(404, queue_id=queue_id)
            self.assertEqual((answer['code'], answer['field']), ('not_found', 'queue_id'))
        self.assertFalse(self._tickets())

    def test_entry_issue_outside_the_issuing_hours_is_409(self):
        self.close_issuing()
        self.assertEqual(self._take(409)['code'], 'conflict')
        self.assertFalse(self._tickets())
        self.assertFalse(any(service['issuing_open'] for service in self.answer('entry', self.entry)['queues']))

    def test_entry_retry_with_the_same_key_returns_the_same_ticket(self):
        first = self._take()
        self.close_issuing()
        again = self._take()
        self.assertEqual((again['access'], again['slip']['number']), (first['access'], first['slip']['number']))
        self.assertEqual(len(self._tickets()), 1)
        self.assert_spent(ENTRY_ISSUE_COUNTER, self.settings, 2)

    def test_entry_issue_is_capped_at_thirty_a_minute_per_branch(self):
        self.assertEqual(ENTRY_ISSUE_LIMIT, 30)
        body = {**self.entry, 'queue_id': self.queue_a.id, 'request_key': KEY}
        self.assert_capped('entry/tickets', body, ENTRY_ISSUE_COUNTER, self.settings, ENTRY_ISSUE_LIMIT)
        # Reading the entry has its own budget.
        self.answer('entry', self.entry)

    def test_ticket_page_has_exactly_the_public_keys(self):
        first, second = self.issue(display_label='Falcon'), self.issue()
        view = self.answer(*self._request(second))
        self.assertEqual(set(view), TICKET_KEYS)
        self.assertEqual(view, {
            'number': second.number, 'branch_name': self.env.company.name, 'queue_public_label': self.queue_a.public_label,
            'state': 'waiting', 'label': None, 'destination': None, 'waiting_ahead': 1, 'estimated_wait_minutes': None,
            'can_cancel': True,
        })
        self.assertIsNone(self.answer(*self._request(first))['label'])
        self.settings.display_identity = 'label'
        self.assertEqual(self.answer(*self._request(first))['label'], 'Falcon')

    def test_ticket_page_follows_the_ticket(self):
        ticket = self.issue()
        step = self.call(ticket)
        called = self.answer(*self._request(ticket))
        self.assertEqual(set(called), TICKET_KEYS)
        self.assertEqual((called['state'], called['waiting_ahead'], called['can_cancel']), ('called', None, False))
        self.assertEqual(called['destination'], self.point_1._liwan_destination(self.queue_a))
        self.service._liwan_start(step)
        self.assertEqual(self.answer(*self._request(ticket))['state'], 'serving')
        self.service._liwan_transfer(step, self.queue_b)
        waiting = self.answer(*self._request(ticket))
        self.assertEqual(
            (waiting['state'], waiting['queue_public_label'], waiting['destination'], waiting['waiting_ahead']),
            ('waiting', self.queue_b.public_label, None, 0),
        )
        self.service._liwan_finish(self.service._liwan_start(self.call(ticket)))
        closed = self.answer(*self._request(ticket))
        self.assertEqual((closed['state'], closed['destination'], closed['can_cancel']), ('closed', None, False))

    def test_visitor_cancels_only_while_waiting(self):
        self.settings.display_identity = 'label'
        waiting, called = self.issue(display_label='Falcon'), self.issue()
        step = self.call(called)
        self.assertEqual(self.answer(*self._request(called, '/cancel'), status=409)['code'], 'conflict')
        self.assertEqual((called.state, step.state), ('open', 'called'))
        view = self.answer(*self._request(waiting, '/cancel'))
        self.assertEqual(set(view), TICKET_KEYS)
        self.assertEqual((view['state'], view['label'], view['can_cancel']), ('closed', None, False))
        self.assertEqual((waiting.state, waiting.step_ids.outcome), ('closed', 'cancelled'))
        self.answer(*self._request(waiting, '/cancel'), status=409)

    def test_a_read_only_branch_or_an_unpaid_tenant_is_read_but_takes_no_issue_or_cancel(self):
        ticket = self.issue()
        # In an unpaid tenant the route's feature is closed to writes, which answers as a wrong token does.
        for enter, status, code in (
            (self.make_branch_read_only, 403, 'branch_read_only'), (self.suspend_for_payment, 404, 'not_found'),
        ):
            enter()
            self.answer('entry', self.entry)
            self.answer(*self._request(ticket))
            self.assertEqual(self._take(status)['code'], code)
            self.assertEqual(self.answer(*self._request(ticket, '/cancel'), status=status)['code'], code)
            self.assertEqual((self._tickets(), ticket.state, ticket.step_ids.state), (ticket, 'open', 'waiting'))

    def test_yesterdays_ticket_is_404(self):
        ticket = self.issue()
        with self.service._liwan_writing():
            ticket.write({'day': ticket.day - timedelta(days=1)})
        for action in ('', '/cancel'):
            self.answer(*self._request(ticket, action), status=404)
        self.assertEqual(ticket.state, 'open')

    def test_wrong_token_unknown_ticket_and_closed_feature_answer_the_same_404(self):
        ticket, other, foreign = self.issue(), self.issue(), self.other_ticket()
        issue = {**self.entry, 'queue_id': self.queue_a.id, 'request_key': KEY}
        refused = {
            'wrong token on entry': ('entry', {**self.entry, 'token': 'wrong'}),
            'wrong token on entry tickets': ('entry/tickets', {**issue, 'token': 'wrong'}),
        }
        for action in ('', '/cancel'):
            refused.update({
                f'wrong token on ticket{action}': (f'tickets/{ticket.id}{action}', {'token': 'wrong'}),
                f'token of another ticket on ticket{action}': (f'tickets/{ticket.id}{action}', {'token': other.access_token}),
                f'unknown ticket{action}': (f'tickets/{foreign.id + 1000}{action}', {'token': ticket.access_token}),
                f'outside the tenant{action}': self._request(foreign, action),
            })
        valid = [('entry', self.entry), ('entry/tickets', issue), self._request(ticket), self._request(ticket, '/cancel')]
        self.assert_refused_alike(refused, valid, 'queue.mobile')

    def test_a_device_token_opens_no_ticket_and_no_entry(self):
        _device, token = self.paired('kiosk')
        self.answer(f'tickets/{self.issue().id}', {'token': token}, status=404)
        self.answer('entry', {**self.entry, 'token': token}, status=404)

    def test_a_token_in_the_query_string_is_not_read(self):
        ticket = self.issue()
        for action in ('', '/cancel'):
            self.answer(f'tickets/{ticket.id}{action}?token={ticket.access_token}', status=404)
        for path in ('entry', 'entry/tickets'):
            self.answer(f'{path}?branch_id={self.env.company.id}&token={self.settings.public_token}', status=404)
        self.assertEqual(ticket.state, 'open')

    def test_over_budget_is_429(self):
        ticket = self.issue()
        self.assert_capped(*self._request(ticket), TICKET_COUNTER, ticket, TICKET_LIMIT)
        # Following and cancelling spend the same budget.
        self.answer(*self._request(ticket, '/cancel'), status=429)
        self.assertEqual(ticket.state, 'open')
        self.assert_capped('entry', self.entry, ENTRY_READ_COUNTER, self.settings, ENTRY_READ_LIMIT)

    def test_a_refused_request_still_spends_the_budget(self):
        ticket = self.issue()
        self.call(ticket)
        self.answer(*self._request(ticket, '/cancel'), status=409)
        self.assert_spent(TICKET_COUNTER, ticket, 1)
        self.close_issuing()
        self._take(409)
        self._take(422, request_key='short')
        self.assert_spent(ENTRY_ISSUE_COUNTER, self.settings, 2)
