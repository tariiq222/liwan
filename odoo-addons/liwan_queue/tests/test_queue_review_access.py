# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Boundaries the task reviews left untested: company links, single-capability roles and a branch-only manager."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueRouteCase


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestQueueReviewAccess(LiwanQueueRouteCase):

    def test_a_point_and_hours_never_link_a_service_of_another_company(self):
        Point, Hours = self.env['liwan.queue.point'], self.env['liwan.queue.hours']
        interval = {'weekday': 0, 'from_minute': 0, 'to_minute': 60}
        for operation in (
            lambda: Point.create({'label': '7', 'queue_ids': [Command.set(self.other_queue.ids)]}),
            lambda: self.point_1.write({'queue_ids': [Command.link(self.other_queue.id)]}),
            lambda: Hours.create({**interval, 'queue_id': self.other_queue.id}),
            lambda: Hours.create({**interval, 'queue_id': self.queue_a.id}).write({'queue_id': self.other_queue.id}),
        ):
            with self.assertRaises(UserError), self.cr.savepoint():
                operation()
                self.env.flush_all()

    def test_reports_read_alone_reads_the_report_and_nothing_to_act_on(self):
        service = self.env['liwan.queue.service'].with_user(self.agent)
        service._liwan_open_point(self.point_1.with_user(self.agent))
        ticket = self.issue()
        step = service._liwan_call_next(self.queue_a.with_user(self.agent), point=self.point_1.with_user(self.agent))
        service._liwan_finish(service._liwan_start(step))
        user = self.user_with('queue.reports.read')
        self.sign_in(user)
        report = self.send('GET', 'reports')
        self.assertEqual([(row['id'], row['served']) for row in report['by_queue']], [(self.queue_a.id, 1)])
        self.assertEqual([row['name_ar'] for row in report['by_point']], [self.point_1.label])
        self.assertEqual([row['name_ar'] for row in report['by_agent']], [self.agent.name])
        for path in ('board', 'tickets', f'tickets/{ticket.id}', 'queues', 'points', 'settings', 'devices'):
            self.send('GET', path, status=403)
        self.send('POST', 'tickets', {'queue_id': self.queue_a.id}, status=403)
        self.send('PATCH', f'queues/{self.queue_a.id}', {'sequence': 1}, status=403)
        self.send('PATCH', 'settings', {'revision': 0, 'recall_limit': 2}, status=403)

    def test_settings_manage_alone_manages_the_branch_and_serves_nobody(self):
        self.env['liwan.queue.service']._liwan_open_point(self.point_1)
        ticket = self.issue()
        user = self.user_with('queue.settings.manage')
        self.sign_in(user)
        self.assertEqual(self.send('GET', 'settings')['revision'], 0)
        self.assertEqual(self.send('PATCH', 'settings', {'revision': 0, 'recall_limit': 2})['recall_limit'], 2)
        self.assertEqual(self.send('GET', 'settings')['revision'], 1)
        self.send('GET', 'devices')
        created = self.send('POST', 'queues', {'name_ar': 'ج', 'name_en': 'C', 'public_label': 'ج', 'prefix': 'C'})
        self.send('PATCH', f'queues/{created["id"]}', {'active': False})
        # The open ticket is seen: the role reads tickets for this refusal.
        self.send('PATCH', f'queues/{self.queue_a.id}', {'active': False}, status=409)
        self.send('PATCH', f'queues/{self.queue_a.id}', {'prefix': 'Z'}, status=409)
        self.assertIsNone(self.send('POST', f'points/{self.point_1.id}/close')['operator'])
        self.send('PATCH', f'points/{self.point_1.id}', {'active': False})
        # The roadmap gives the lists and the board to board.read, which this role does not hold.
        for path in ('queues', 'points', 'priorities', 'hours', 'board', 'tickets', 'reports'):
            self.send('GET', path, status=403)
        self.send('POST', f'points/{self.point_2.id}/open', status=403)
        self.send('POST', 'tickets', {'queue_id': self.queue_a.id}, status=403)
        self.send('POST', f'tickets/{ticket.id}/cancel', status=403)
        self.assertEqual(ticket.state, 'open')

    def test_a_manager_of_a_branch_alone_changes_no_configuration_of_the_parent(self):
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Queue config branch', 'parent_id': company.id})
        user = new_test_user(
            self.env, login='queue_config_branch', password='queue_config_branch_pass_123',
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set((company | branch).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_queue.role_queue_manager').id, 'company_id': branch.id,
        })
        priority = self.env['liwan.queue.priority'].create({'name_ar': 'أ', 'name_en': 'A'})
        hours = self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 0, 'to_minute': 60})
        models = ('liwan.queue.queue', 'liwan.queue.point', 'liwan.queue.priority', 'liwan.queue.hours')
        counts = [self.env[model].search_count([]) for model in models]
        self.sign_in(user)
        for path, body in (
            ('queues', {'name_ar': 'ج', 'name_en': 'C', 'public_label': 'ج', 'prefix': 'C'}),
            ('points', {'label': '7'}),
            ('priorities', {'name_ar': 'ب', 'name_en': 'B'}),
            ('hours', {'weekday': 1, 'from_minute': 0, 'to_minute': 60}),
        ):
            self.send('POST', path, body, status=403)
        for path, body in (
            (f'queues/{self.queue_a.id}', {'sequence': 1}),
            (f'points/{self.point_1.id}', {'label': '9'}),
            (f'priorities/{priority.id}', {'weight': 9}),
            (f'hours/{hours.id}', {'to_minute': 90}),
        ):
            self.send('PATCH', path, body, status=404)
        self.send('DELETE', f'hours/{hours.id}', status=404)
        self.assertEqual([self.env[model].search_count([]) for model in models], counts)
        self.assertEqual((self.point_1.label, priority.weight, hours.to_minute), ('1', 1, 60))
