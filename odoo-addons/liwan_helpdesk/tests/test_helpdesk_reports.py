# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The numbers of the desk: first response, resolution, service-level compliance and each agent's load."""
from datetime import timedelta

from odoo import fields
from odoo.fields import Command
from odoo.tests import new_test_user

from .common import LiwanHelpdeskCase, company_values


class ReportsApiTest(LiwanHelpdeskCase):

    def report(self, period=None):
        url = '/api/v1/helpdesk/reports' + ('?period=%s' % period if period else '')
        response = self.api('GET', url)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_manager_reads_the_numbers_of_the_period(self):
        self.as_user(self.agent)
        first = self.ticket_body(subject='First')
        second = self.ticket_body(subject='Second')
        self.as_user(self.agent2)
        third = self.ticket_body(subject='Third')
        self.as_user(self.supervisor)
        # One answered, one closed, one still waiting for a first reply.
        self.api('POST', f'/api/v1/helpdesk/tickets/{first["id"]}/messages', json={'body': 'On it.'})
        self.api('POST', f'/api/v1/helpdesk/tickets/{second["id"]}/close', json={})
        self.assertTrue(third)
        body = self.report('30')
        self.assertEqual(body['total'], 3)
        self.assertEqual(body['open'], 2)
        self.assertEqual(body['closed'], 1)
        self.assertEqual(body['kpis']['first_response_answered'], 1)
        self.assertIsNotNone(body['kpis']['first_response_hours'])
        self.assertIsNotNone(body['kpis']['resolution_hours'])
        self.assertEqual(body['kpis']['sla_compliance_percent'], None)
        names = [row['name'] for row in body['agents']]
        self.assertIn(self.agent2.name, names)
        self.assertEqual(sum(row['count'] for row in body['stages']), 3)
        self.assertEqual([row['value'] for row in body['periods']], ['7', '30', '90', '365'])

    def test_a_period_leaves_old_tickets_out(self):
        self.as_user(self.agent)
        ticket = self.ticket_body()
        self.env['helpdesk.ticket'].browse(ticket['id']).write({
            'create_date': fields.Datetime.now() - timedelta(days=200),
        })
        self.env.invalidate_all()
        self.as_user(self.supervisor)
        self.assertEqual(self.report('7')['total'], 0)
        self.assertEqual(self.report('365')['total'], 1)
        # An unknown period falls back to the default instead of failing.
        self.assertEqual(self.report('999')['period'], 30)

    def test_service_levels_count_as_met_or_late(self):
        stages = self.env['helpdesk.ticket.stage'].search([('team_ids', 'in', self.team.ids)], order='sequence')
        self.team.use_sla = True
        target = stages.filtered(lambda stage: stage.sequence > stages[0].sequence)[:1]
        policy = self.env['helpdesk.sla'].create({
            'name': 'Answer in 4h', 'company_id': self.company.id, 'days': 0, 'hours': 4,
            'stage_id': target.id, 'team_ids': [(6, 0, self.team.ids)],
        })
        self.as_user(self.agent)
        met = self.ticket_body(subject='Met')
        late = self.ticket_body(subject='Late')
        self.as_user(self.agent)
        self.api('POST', f'/api/v1/helpdesk/tickets/{met["id"]}/stage', json={'stage_id': target.id})
        rows = self.env['helpdesk.ticket.sla'].search([('ticket_id', '=', late['id'])])
        rows.write({'deadline': fields.Datetime.now() - timedelta(hours=1), 'state': 'expired'})
        self.as_user(self.supervisor)
        body = self.report('30')
        self.assertEqual(body['kpis']['sla_met'], 1)
        self.assertEqual(body['kpis']['sla_late'], 1)
        self.assertEqual(body['kpis']['sla_compliance_percent'], 50.0)
        self.assertTrue(policy.active)
        overdue = [row for row in body['agents'] if row['overdue']]
        self.assertTrue(overdue)

    def test_only_the_report_readers_open_the_page(self):
        self.as_user(self.agent)
        response = self.api('GET', '/api/v1/helpdesk/reports')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.as_user(self.supervisor)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/reports').status_code, 200)

    def test_the_numbers_of_another_company_stay_out(self):
        foreign = self.env['helpdesk.ticket'].create({
            'name': 'Other tenant', 'description': '<p>Other</p>', 'company_id': self.other_company.id,
            'team_id': self.other_team.id, 'stage_id': self.other_team._get_applicable_stages()[:1].id,
        })
        self.assertTrue(foreign)
        self.as_user(self.agent)
        self.ticket_body(subject='Mine')
        self.as_user(self.supervisor)
        body = self.report('30')
        self.assertEqual(body['total'], 1)
        self.assertEqual([row['count'] for row in body['stages']], [1])


class ReportsCompanyScopeTest(LiwanHelpdeskCase):
    """A report measures the tickets of one company against that company's own targets.

    A delegated branch keeps its own settings, so a parent's target applied to a branch ticket would
    report a compliance nobody promised. The lead holds the desk supervisor role in both companies, which
    pins both into the request's working set: the report still answers for the company the session works in.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A company without a chart keeps the branch fixture free of the accounting precommit a child inherits.
        cls.root = cls.env['res.company'].create(company_values(cls.env, 'Report root'))
        cls.branch = cls.env['res.company'].create(
            company_values(cls.env, 'Report branch', parent_id=cls.root.id))
        cls.root_team = cls._team(cls.root, 'Root support')
        cls.branch_team = cls._team(cls.branch, 'Branch support')
        cls.env['liwan.helpdesk.settings'].create([
            {'company_id': cls.root.id, 'first_response_hours': 5, 'resolution_hours': 40},
            {'company_id': cls.branch.id, 'first_response_hours': 2, 'resolution_hours': 16},
        ])
        supervisor = cls.env.ref('liwan_helpdesk.role_helpdesk_supervisor')
        cls.lead = new_test_user(
            cls.env, login='report_branch_lead', password='report_branch_lead_pass_123', name='report_branch_lead',
            groups='liwan_core.group_employee', company_id=cls.root.id,
            company_ids=[Command.set([cls.root.id, cls.branch.id])],
        )
        cls.env['liwan.access.assignment'].create([
            {'user_id': cls.lead.id, 'role_id': supervisor.id, 'company_id': cls.root.id},
            {'user_id': cls.lead.id, 'role_id': supervisor.id, 'company_id': cls.branch.id},
        ])
        cls._ticket(cls.root, cls.root_team, 'Root printer')
        cls._ticket(cls.branch, cls.branch_team, 'Branch printer')

    @classmethod
    def _ticket(cls, company, team, subject):
        return cls.env['helpdesk.ticket'].create({
            'name': subject, 'description': '<p>Report fixture</p>', 'company_id': company.id,
            'team_id': team.id, 'stage_id': team._get_applicable_stages()[:1].id, 'user_id': cls.lead.id,
        })

    def sign_in(self):
        self.authenticate(self.lead.login, f'{self.lead.login}_pass_123')

    def switch(self, company):
        response = self.api('POST', '/api/v1/me/company', json={'company_id': company.id})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def report(self):
        response = self.api('GET', '/api/v1/helpdesk/reports?period=30')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_report_of_the_parent_company_leaves_the_branch_numbers_out(self):
        self.sign_in()
        body = self.report()
        # The branch ticket is inside the working set, yet the parent answers for the parent's desk only.
        self.assertEqual(body['total'], 1)
        self.assertEqual(body['kpis']['first_response_target'], 5)
        self.assertEqual(body['kpis']['resolution_target'], 40)

    def test_the_report_of_the_branch_measures_against_the_branch_targets(self):
        self.sign_in()
        self.switch(self.branch)
        body = self.report()
        self.assertEqual(body['total'], 1)
        self.assertEqual(body['kpis']['first_response_target'], 2)
        self.assertEqual(body['kpis']['resolution_target'], 16)
