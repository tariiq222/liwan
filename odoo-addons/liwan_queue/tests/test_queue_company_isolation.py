# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Per-request company isolation of the ticket, service point and board routes."""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import BASE
from odoo.addons.liwan_api.tests.common import (
    CompanyIsolationCase,
    assert_isolation_discovery,
    cover_isolation_routes,
)
from odoo.addons.liwan_queue.models.access_service import BOARD_READ, TICKETS_ISSUE

EXPECTED_GET_RECORD_ROUTES = 1
MOVES = ('recall', 'postpone', 'start', 'finish', 'no-show', 'transfer', 'cancel')
POINT_ACTIONS = ('open', 'next', 'close')

cover_isolation_routes([f'{BASE}/tickets/<int:ticket_id>'], 'liwan_queue/tests/test_queue_company_isolation.py')


@tagged('post_install', '-at_install', 'liwan')
class TestQueueCompanyIsolation(CompanyIsolationCase):
    """The user manages the queues of the parent P, of its branches P1 and P2 and of the independent company C."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.by_tag = {'p': cls.company_p, 'p1': cls.company_p1, 'p2': cls.company_p2, 'c': cls.company_c}
        manager = cls.env.ref('liwan_queue.role_queue_manager')
        cls.recs = {}
        for tag, company in cls.by_tag.items():
            cls.env['liwan.access.assignment'].create({
                'user_id': cls.iso_user.id, 'role_id': manager.id, 'company_id': company.id,
            })
            queue, target = cls.env['liwan.queue.queue'].create([
                {'company_id': company.id, 'name_ar': prefix, 'name_en': prefix, 'public_label': prefix, 'prefix': prefix}
                for prefix in ('A', 'B')
            ])
            cls.recs[tag] = {
                'queue': queue,
                'target': target,
                'point': cls.env['liwan.queue.point'].create({
                    'company_id': company.id, 'label': tag, 'queue_ids': [Command.set(queue.ids)],
                }),
                'ticket': cls.env['liwan.queue.service'].with_company(company)._liwan_issue(queue, source='reception'),
            }

    def _others(self, current):
        return [rec for tag, rec in self.recs.items() if tag != current]

    def _status(self, method, path, json=None):
        return self.api(method, f'{BASE}/{path}', json=json).status_code

    def test_each_route_sees_only_the_working_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            own = self.recs[current]
            self.assertVisible(f'{BASE}/tickets/{own["ticket"].id}')
            listed = self.assertVisible(f'{BASE}/tickets').json()
            self.assertEqual(([item['id'] for item in listed['items']], listed['total']), (own['ticket'].ids, 1), current)
            board = self.assertVisible(f'{BASE}/board').json()
            self.assertEqual({row['queue']['id'] for row in board['queues']}, {own['queue'].id, own['target'].id}, current)
            self.assertEqual([row['id'] for row in board['points']], own['point'].ids, current)
            self.assertEqual([ticket['id'] for row in board['queues'] for ticket in row['next']], own['ticket'].ids, current)

    def test_a_ticket_of_another_company_is_hidden_every_way(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            for tag, rec in self.recs.items():
                if tag != current:
                    self.assertHiddenEveryWay('GET', f'{BASE}/tickets/{rec["ticket"].id}', self.by_tag[tag].id)

    def test_no_action_reaches_another_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            for rec in self._others(current):
                for move in MOVES:
                    body = {'queue_id': self.recs[current]['queue'].id} if move == 'transfer' else None
                    self.assertEqual(self._status('POST', f'tickets/{rec["ticket"].id}/{move}', body), 404, move)
                for action in POINT_ACTIONS:
                    self.assertEqual(self._status('POST', f'points/{rec["point"].id}/{action}'), 404, action)
                self.assertEqual(self._status('POST', 'tickets', {'queue_id': rec['queue'].id}), 404)
                own = f'tickets/{self.recs[current]["ticket"].id}/transfer'
                self.assertEqual(self._status('POST', own, {'queue_id': rec['target'].id}), 422)
        for rec in self.recs.values():
            self.assertEqual((rec['ticket'].step_ids.state, rec['ticket'].step_ids.queue_id), ('waiting', rec['queue']))
            self.assertFalse(rec['point'].operator_id)

    def _branch_agent(self, login):
        """A member of P and P1 who is a queue agent in P1 only."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', groups='liwan_core.group_employee',
            company_id=self.company_p.id, company_ids=[Command.set((self.company_p | self.company_p1).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_queue.role_queue_agent').id, 'company_id': self.company_p1.id,
        })
        return user

    def test_a_capability_held_in_a_branch_opens_nothing_of_the_parent(self):
        user = self._branch_agent('iso_branch_agent')
        self.authenticate(user.login, f'{user.login}_pass_123')
        own = self.recs['p']
        self.assertEqual(self._status('GET', 'board'), 403)
        self.assertEqual(self.assertVisible(f'{BASE}/tickets').json(), {'items': [], 'total': 0})
        self.assertHidden(f'{BASE}/tickets/{own["ticket"].id}')
        self.assertEqual(self._status('POST', 'tickets', {'queue_id': own['queue'].id}), 404)
        for action in POINT_ACTIONS:
            self.assertEqual(self._status('POST', f'points/{own["point"].id}/{action}'), 404, action)
        for move in MOVES:
            self.assertEqual(self._status('POST', f'tickets/{own["ticket"].id}/{move}', {'queue_id': own['target'].id}), 404, move)
        self.assertEqual(own['ticket'].step_ids.state, 'waiting')

    def test_calling_in_a_branch_does_not_add_to_issuing_in_the_parent(self):
        user = self._branch_agent('iso_branch_caller')
        permissions = self.env['liwan.access.permission'].search([('key', 'in', (BOARD_READ, TICKETS_ISSUE))])
        role = self.env['liwan.access.role'].create({
            'name_ar': 'استقبال', 'type': 'custom', 'company_id': self.company_p.id,
            'permission_ids': [Command.set(permissions.ids)],
        })
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': role.id, 'company_id': self.company_p.id,
        })
        own = self.recs['p']
        service = self.env['liwan.queue.service'].with_company(self.company_p)
        service._liwan_mark_called(own['ticket'].step_ids, point=own['point'])
        self.authenticate(user.login, f'{user.login}_pass_123')
        self.assertEqual(self.assertVisible(f'{BASE}/tickets/{own["ticket"].id}').json()['actions'], ['cancel'])
        # The call routes look only in the branch; the transfer route finds the ticket, which only a caller may move now.
        for move, status in (('recall', 404), ('postpone', 404), ('start', 404), ('no-show', 404), ('transfer', 403)):
            self.assertEqual(self._status('POST', f'tickets/{own["ticket"].id}/{move}', {'queue_id': own['target'].id}), status, move)
        self.assertEqual(own['ticket'].step_ids.state, 'called')

    def test_discovery_covers_every_get_record_route(self):
        assert_isolation_discovery(self, 'liwan_queue', EXPECTED_GET_RECORD_ROUTES)
