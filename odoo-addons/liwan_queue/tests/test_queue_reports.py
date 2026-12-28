# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueRouteCase
from .fake_consumer import FakeConsumer
from odoo.addons.liwan_api.tests.common import set_probe_feature

REPORT_KEYS = {'from', 'to', 'by_queue', 'by_point', 'by_agent'}
ROW_KEYS = {
    'id', 'name_ar', 'name_en', 'issued', 'called', 'served', 'no_show', 'cancelled', 'transferred', 'avg_wait_seconds',
    'avg_service_seconds',
}
FIGURES = ('issued', 'called', 'served', 'no_show', 'cancelled', 'transferred')
VISIT = 'test.visit'
# 2026-01-05 in UTC and in Riyadh alike.
DAY = '2026-01-05'


def at_minute(minute):
    return f'{DAY} 06:{minute:02d}:00'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueReports(LiwanQueueRouteCase):

    def setUp(self):
        super().setUp()
        self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})
        self.service = self.env['liwan.queue.service']

    def _call(self, ticket, user=None, point=None):
        self.env.flush_all()
        service = self.service.with_user(user or self.agent)
        return service._liwan_mark_called(ticket.step_ids[-1:], point=point or self.point_1)

    def _serve(self, ticket, called, started, finished, **kwargs):
        """Call TICKET, start and finish it at those minutes."""
        with self.at(at_minute(called)):
            step = self._call(ticket, **kwargs)
        with self.at(at_minute(started)):
            self.service._liwan_start(step)
        with self.at(at_minute(finished)):
            self.service._liwan_finish(step)

    def _report(self, query=f'?from={DAY}&to={DAY}', status=200):
        return self.send('GET', f'reports{query}', status=status)

    def _names(self, rows):
        return [(row['name_ar'], row['name_en']) for row in rows]

    def _figures(self, rows):
        return {row['id']: tuple(row[name] for name in FIGURES) for row in rows}

    def test_rows_count_each_outcome_per_service_point_and_agent(self):
        self.queue_a.no_show_action = 'back_of_line'
        with self.at(at_minute(0)):
            served, missed, moved = self.issue(), self.issue(), self.issue()
        self._serve(served, 1, 2, 3)
        with self.at(at_minute(4)):
            self.service._liwan_no_show(self._call(missed))
            # The step that waits again after the no-show: no point and no agent.
            self.service._liwan_cancel(missed)
            self.service._liwan_transfer(moved.step_ids, self.queue_b)
        self._serve(moved, 5, 6, 7, user=self.manager, point=self.point_2)

        self.sign_in(self.manager)
        report = self._report()
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual((report['from'], report['to']), (DAY, DAY))
        for row in report['by_queue'] + report['by_point'] + report['by_agent']:
            self.assertEqual(set(row), ROW_KEYS)
        self.assertEqual(self._figures(report['by_queue']), {
            self.queue_a.id: (3, 2, 1, 1, 1, 1),
            self.queue_b.id: (0, 1, 1, 0, 0, 0),
        })
        self.assertEqual(self._figures(report['by_point']), {
            self.point_1.id: (None, 2, 1, 1, 0, 0),
            self.point_2.id: (None, 1, 1, 0, 0, 0),
        })
        self.assertEqual(self._figures(report['by_agent']), {
            self.agent.id: (None, 2, 1, 1, 0, 0),
            self.manager.id: (None, 1, 1, 0, 0, 0),
        })
        self.assertEqual(self._names(report['by_queue']), [('الاستقبال', 'Reception'), ('الصيدلية', 'Pharmacy')])
        self.assertEqual(self._names(report['by_point']), [('1', None), ('2', None)])
        self.assertCountEqual(self._names(report['by_agent']), [(self.agent.name, None), (self.manager.name, None)])

    def test_average_wait_is_called_at_minus_entered_at(self):
        with self.at(at_minute(0)):
            first, second = self.issue(), self.issue()
            self.issue()
        with self.at(at_minute(3)):
            step = self._call(first)
        with self.at(at_minute(5)):
            # Sent back to the line: ``queued_at`` moves, ``entered_at`` does not.
            self.service._liwan_postpone(step)
        with self.at(at_minute(10)):
            self._call(first)
        with self.at(at_minute(20)):
            self._call(second, user=self.manager, point=self.point_2)
        self.sign_in(self.manager)
        row = self._report()['by_queue'][0]
        self.assertEqual((row['issued'], row['called'], row['avg_wait_seconds']), (3, 2, 900))
        self.assertIsNone(row['avg_service_seconds'])

    def test_service_time_counts_only_steps_with_started_at(self):
        with self.at(at_minute(0)):
            ticket = self.issue()
        self._serve(ticket, 1, 2, 6)
        FakeConsumer(self, VISIT, owns=True)
        with self.at(at_minute(10)):
            self.service._liwan_ensure_ticket(self.queue_a, [(VISIT, '1')], 'booked')
            self.service._liwan_answer((VISIT, '1'))
        with self.at(at_minute(50)):
            self.service._liwan_close((VISIT, '1'), 'served')
        self.sign_in(self.manager)
        row = self._report()['by_queue'][0]
        self.assertEqual((row['served'], row['called'], row['avg_service_seconds']), (2, 1, 240))

    def test_a_step_the_day_end_closed_is_served_but_has_no_service_time(self):
        with self.at(at_minute(0)):
            finished, forgotten = self.issue(), self.issue()
        self._serve(finished, 1, 2, 6)
        with self.at(at_minute(7)):
            step = self._call(forgotten)
            self.service._liwan_start(step)
        with self.at('2026-01-06 06:00:00'):
            self.service._liwan_close_day(fields.Datetime.now())
        self.assertTrue(step.auto_closed)
        self.sign_in(self.manager)
        row = self._report()['by_queue'][0]
        self.assertEqual((row['served'], row['avg_service_seconds']), (2, 240))

    def test_an_agent_outside_the_companies_of_the_reader_is_still_named(self):
        former = new_test_user(
            self.env, login='queue_former', name='Former Agent', groups='liwan_core.group_employee',
            company_id=self.other_company.id, company_ids=[Command.set(self.other_company.ids)],
        )
        with self.at(at_minute(0)):
            step = self._call(self.issue())
        with self.service._liwan_writing():
            step.write({'called_by_id': former.id})
        # ``access.users.read`` narrows the users its holder reads to those of the working company.
        self.sign_in(self.user_with('queue.reports.read', 'access.users.read', 'access.roles.read'))
        rows = self._report()['by_agent']
        self.assertEqual([(row['id'], row['name_ar']) for row in rows], [(former.id, 'Former Agent')])

    def test_from_and_to_default_to_today(self):
        ticket = self.issue()
        with self.at(at_minute(0)):
            self.issue()
        self.sign_in(self.manager)
        report = self._report('')
        today = ticket.day.isoformat()
        self.assertEqual((report['from'], report['to']), (today, today))
        self.assertEqual(self._figures(report['by_queue']), {self.queue_a.id: (1, 0, 0, 0, 0, 0)})
        self.assertEqual((report['by_point'], report['by_agent']), ([], []))

    def test_range_longer_than_92_days_is_422(self):
        self.sign_in(self.manager)
        self._report('?from=2026-01-01&to=2026-04-02')
        for query, field in (
            ('?from=2026-01-01&to=2026-04-03', 'to'),
            ('?from=2026-01-02&to=2026-01-01', 'to'),
            ('?from=2026-13-01', 'from'),
            ('?from=', 'from'),
            ('?to=20260105', 'to'),
            ('?to=%00', 'to'),
        ):
            self.assertEqual(self._report(query, status=422)['field'], field, query)

    def test_needs_reports_read_and_the_feature(self):
        self.sign_in(self.user_with('queue.reports.read'))
        self._report('')
        for user in (self.agent, self.outsider):
            self.sign_in(user)
            self._report('', status=403)
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self.sign_in(self.manager)
        self._report('', status=403)

    def test_a_grant_in_a_branch_does_not_open_the_report_of_the_parent(self):
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Queue child branch', 'parent_id': company.id})
        user = new_test_user(
            self.env, login='queue_branch_reader', password='queue_branch_reader_pass_123',
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set((company | branch).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_queue.role_queue_manager').id, 'company_id': branch.id,
        })
        self.sign_in(user)
        self._report('', status=403)

    def test_another_company_is_not_counted(self):
        # A reader of both a parent and its branch: the record rule admits the branch, so only the report leaves it out.
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Queue child branch', 'parent_id': company.id})
        user = new_test_user(
            self.env, login='queue_two_branches', password='queue_two_branches_pass_123',
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set((company | branch).ids)],
        )
        role = self.env.ref('liwan_queue.role_queue_manager')
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': each.id} for each in (company, branch)
        ])
        queue = self.env['liwan.queue.queue'].create({
            'company_id': branch.id, 'name_ar': 'فرع', 'name_en': 'Branch', 'public_label': 'فرع', 'prefix': 'A',
        })
        self.service.with_company(branch)._liwan_issue(queue, source='reception')
        self.other_ticket()
        self.issue()
        self.sign_in(user)
        self.assertEqual(self._figures(self._report('')['by_queue']), {self.queue_a.id: (1, 0, 0, 0, 0, 0)})
